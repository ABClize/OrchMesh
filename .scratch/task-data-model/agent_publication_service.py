"""Real DBOS, PostgreSQL, FastAPI, local scripted model, two synthetic accounts."""

import asyncio
import json
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from context_service import (
    api,
    call,
    connect,
    database,
    docker,
    dump,
    model_server,
    register,
    sign_in,
    tool_names,
    until,
)
from resource_revocation import answer, question

PROMOTE = "--promote" in sys.argv
SPEC = "--via-spec" in sys.argv
V1 = {
    "name": "Quote",
    "description": "Rates",
    "instructions": "RELEASE_A1",
    "tools": ["collaboration"],
}
V2 = {**V1, "instructions": "RELEASE_A2", "tools": ["collaboration", "execution"]}


class Runner:
    aid: str
    first: str

    def __init__(self):
        self.captures = {}

    def __call__(self, user, seen, body):
        if "AFTER_EDIT" in user:
            self.captures["mixed"] = body
        if user == "PENDING":
            return question() if "confirm" not in seen else {"content": "COMPLETED"}
        for command in ("NEXT_CHECK", "BRANCH_CHECK"):
            if command in user:
                self.captures[command] = body
                return {"content": "NEW_ANSWER"}
        if user == "PINNED_WORK":
            self.captures["old"] = body
            if "confirm" not in seen:
                return question()
            if "stale" not in seen:
                return call(
                    "stale",
                    "start_agent_task",
                    agent_id=self.aid,
                    version_id=self.first,
                    task="LATER_SUB",
                    work_key="stale",
                )
            self.captures["stale"] = seen["stale"]
            if "new" not in seen:
                return call(
                    "new",
                    "start_agent_task",
                    agent_id=self.aid,
                    task="LATER_SUB",
                    work_key="new",
                )
            target = json.loads(seen["new"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[target])
            return {"content": "OLD_ANSWER"}
        if user == "LATER_SUB":
            self.captures["late"] = body
            return {"content": "CHILD_OK"}
        if user == "LITERAL":
            self.captures["literal"] = body
        return {"content": "READY"}


def trial(author, aid, label, text="TRIAL", **extra):
    cid = author("conversations", agent_id="draft:" + aid)["id"]
    job = author(f"conversations/{cid}/runs", request_id=label, text=text, **extra)[
        "id"
    ]
    assert author.wait(cid, job)["result"] == "READY"
    return job


def publish(author, aid, job):
    data = {"confirm": True}
    if PROMOTE:
        data.update(trial_task_id=job)
    return author.client.post(f"agents/{aid}/publish", json=data)


def version(db, tid):
    return db.execute("SELECT version_id FROM task WHERE id=%s", (tid,)).fetchone()[
        "version_id"
    ]


def active(db, aid):
    return db.execute(
        "SELECT published_version FROM agent_definition WHERE id=%s", (aid,)
    ).fetchone()["published_version"]


def count(db, aid):
    return db.execute(
        "SELECT count(*) AS n FROM agent_version WHERE agent_id=%s", (aid,)
    ).fetchone()["n"]


def skill_cases(author, db):
    data = (
        b"---\nname: manual-rate\ndescription: Manual rate\n"
        b"disable-model-invocation: true\n---\nUse the current rate."
    )
    r = author.client.post("skills/upload", files={"file": ("SKILL.md", data)})
    r.raise_for_status()
    binding = {k: r.json()[k] for k in ("id", "revision")}
    bare = {"name": "Rates", "instructions": "Answer questions", "tools": []}
    attached = {**bare, "skills": [binding]}
    target = author("agents", **attached)["id"]
    old = trial(author, target, "plain")
    author.client.put(f"agents/{target}", json=bare).raise_for_status()
    wrong = publish(author, target, old)
    assert wrong.status_code == (409 if PROMOTE else 200), wrong.status_code
    second = author("agents", **{**attached, "name": "Second"})["id"]
    menu = trial(author, second, "selected", "/manual-rate", skills=[binding])
    selected = publish(author, second, menu)
    assert selected.status_code == (200 if PROMOTE else 409), selected.status_code
    plain = trial(author, second, "typed", "/manual-rate")
    typed = publish(author, second, plain)
    assert typed.status_code == 200
    if PROMOTE:
        assert count(db, second) == 1
        assert publish(author, target, plain).status_code == 409
    print(
        "PASS changed binding after untriggered trial, menu, typed",
        wrong.status_code,
        selected.status_code,
        typed.status_code,
    )


def more_cases(author, db, sc):
    kid = author("context/knowledge", title="K", content="VALUE-A")["id"]
    cfg = {**V1, "name": "Other", "knowledge_ids": [kid]}
    aid = author("agents", **cfg)["id"]
    t = trial(author, aid, "first-K")
    author.client.put(
        f"context/knowledge/{kid}", json={"title": "K", "content": "VALUE-B"}
    ).raise_for_status()
    assert publish(author, aid, t).status_code == 409
    later = trial(author, aid, "later-K")
    assert version(db, t) != version(db, later)
    assert publish(author, aid, later).status_code == 200
    print("PASS knowledge changes without draft write. Old trial refused, new OK")
    if PROMOTE:
        assert publish(author, aid, "not-a-real-task").status_code == 409
        owner_run = author.start("ORDINARY", "ordinary", agent_id=aid)
        author.wait(*owner_run)
        assert version(db, owner_run[1]) == active(db, aid)
        assert publish(author, aid, owner_run[1]).status_code == 409
        print("PASS regular successful owner task on same version cannot approve")
    literal = author(
        "agents", **{**V1, "name": "Literal", "instructions": "Keep {{example}}."}
    )["id"]
    cid, job = author.start("LITERAL", "literal-one", agent_id="draft:" + literal)

    def result():
        return next(
            (
                t
                for t in author.tasks(cid)
                if t["id"] == job and t["status"] in ("succeeded", "failed")
            ),
            None,
        )

    done = until(result, "literal braces")
    assert done["status"] == ("failed" if SPEC else "succeeded"), done["status"]
    if not SPEC:
        assert "{{example}}" in dump(sc.captures["literal"])
    else:
        assert "literal" not in sc.captures
    print("PASS literal braces. run(spec=...)", SPEC, "status", done["status"])


def lifecycle_cases(author, user, db, sc):
    aid = author("agents", **{**V1, "name": "Lifecycle"})["id"]
    cid, first = author.start("PRIVATE_SAMPLE", "before-edit", agent_id="draft:" + aid)
    author.wait(cid, first)
    author.client.put(f"agents/{aid}", json=V2).raise_for_status()
    r = author.client.post(
        f"conversations/{cid}/runs",
        json={"text": "AFTER_EDIT", "request_id": "after-edit"},
    )
    if PROMOTE:
        assert r.status_code == 409
        assert "mixed" not in sc.captures
        assert publish(author, aid, first).status_code == 409
        latest = trial(author, aid, "new-window")
    else:
        assert r.status_code == 202
        latest = r.json()["id"]
        author.wait(cid, latest)
        assert version(db, latest) != version(db, first)
        assert all(
            item in dump(sc.captures["mixed"])
            for item in ("PRIVATE_SAMPLE", "RELEASE_A2")
        )
    assert publish(author, aid, latest).status_code == 200
    print("PASS continuing an older trial window after edit", r.status_code)
    current = active(db, aid)
    chat, job = user.start("PENDING", "pending", agent_id=aid)
    q = user.wait(chat, job, "waiting")["questions"][0]
    endpoint = f"agents/{aid}/unpublish"
    if PROMOTE:
        assert (
            author.client.post(
                endpoint, params={"expected_version": "stale"}
            ).status_code
            == 409
        )
        assert active(db, aid) == current
        author.client.post(
            endpoint, params={"expected_version": current}
        ).raise_for_status()
        assert active(db, aid) is None
        assert publish(author, aid, latest).status_code == 409
    else:
        author.client.delete(f"agents/{aid}").raise_for_status()
        assert active(db, aid) == current
    assert all(entry["id"] != aid for entry in user.get("agents"))
    assert user.start("PENDING", "pending", chat) == (chat, job)
    answer(user, job, q)
    assert user.wait(chat, job)["result"] == "COMPLETED"
    assert version(db, job) == current
    r = user.client.post(
        f"conversations/{chat}/runs", json={"text": "NEW", "request_id": "fresh"}
    )
    assert r.status_code == 404
    if PROMOTE:
        new = trial(author, aid, "return-to-market")
        assert publish(author, aid, new).status_code == 200
        assert active(db, aid) != current
        assert (
            author.client.post(
                endpoint, params={"expected_version": current}
            ).status_code
            == 409
        )
        assert user.wait(*user.start("NEW", "fresh", chat))["result"] == "READY"
    print(
        "PASS pending work, duplicate and new request after",
        "unpublish" if PROMOTE else "archive",
    )


def run(pg, folder, model):
    sc = model.scenario
    secret, other = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn) as author:
        asyncio.run(register(dsn, other))
        aid = author("agents", **V1)["id"]
        sc.aid = aid
        j1 = trial(author, aid, "trial-one")
        j2 = trial(author, aid, "trial-two")
        assert (version(db, j1) == version(db, j2)) == PROMOTE
        assert count(db, aid) == (1 if PROMOTE else 2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda j: publish(author, aid, j), [j1, j1]))
        assert all(r.status_code == 200 for r in replies), [
            r.status_code for r in replies
        ]
        released = [r.json()["published_version"] for r in replies]
        assert (len(set(released)) == 1) == PROMOTE
        sc.first = active(db, aid)
        assert (sc.first == version(db, j1)) == PROMOTE
        assert count(db, aid) == (1 if PROMOTE else 4)
        print(
            "PASS two trials + two concurrent confirmations. Rows",
            count(db, aid),
            "live ID matches trial",
            PROMOTE,
        )
        with sign_in(author, other) as user:
            assert publish(user, aid, j1).status_code == 404
            cid = user("conversations", agent_id=aid)["id"]
            r = user.client.post(
                f"conversations/{cid}/inputs",
                files={"file": ("prior.txt", b"INPUT", "text/plain")},
            )
            r.raise_for_status()
            _, root = user.start("PINNED_WORK", "owner-root", cid)
            q = user.wait(cid, root, "waiting")["questions"][0]
            assert version(db, root) == sc.first
            author.client.put(f"agents/{aid}", json=V2).raise_for_status()
            assert active(db, aid) == sc.first
            j3 = trial(author, aid, "trial-three")
            stale = publish(author, aid, j1)
            assert stale.status_code == (409 if PROMOTE else 200), stale.status_code
            assert (active(db, aid) == sc.first) == PROMOTE
            print(
                "PASS old tab confirms with an outdated trial. HTTP", stale.status_code
            )
            assert publish(author, aid, j3).status_code == 200
            newer = active(db, aid)
            assert newer != sc.first and (newer == version(db, j3)) == PROMOTE
            assert count(db, aid) == (2 if PROMOTE else 7)
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn) as author, sign_in(author, other) as user:
        assert user.wait(cid, root, "waiting")["questions"] == [q]
        answer(user, root, q)
        assert user.wait(cid, root)["result"] == "OLD_ANSWER"
        ev = sc.captures
        assert version(db, root) == sc.first and "RELEASE_A1" in dump(ev["old"])
        assert "run_command" not in tool_names(ev["old"])
        assert "409" in ev["stale"], ev["stale"]
        (sub,) = [t["id"] for t in user.tasks(cid) if t["id"] != root]
        assert version(db, sub) == newer and "RELEASE_A2" in dump(ev["late"])
        assert "prior.txt" not in dump(ev["late"])
        print("PASS restart keeps V1, explicit stale child rejected, unpinned child V2")
        branch = user(f"conversations/{cid}/fork", source_task_id=root)["id"]
        for target, text in [(cid, "NEXT_CHECK"), (branch, "BRANCH_CHECK")]:
            _, tid = user.start(text, text, target)
            assert user.wait(target, tid)["result"] == "NEW_ANSWER"
            assert version(db, tid) == newer
            body = ev[text]
            assert "run_command" in tool_names(body)
            assert all(
                k in dump(body) for k in ("RELEASE_A2", "OLD_ANSWER", "prior.txt")
            )
        print(
            "PASS new roots and forks get V2 tools with previous history/file metadata"
        )
        skill_cases(author, db)
        more_cases(author, db, sc)
        lifecycle_cases(author, user, db, sc)
        author.client.delete(f"agents/{aid}").raise_for_status()
        blocked = user.client.post(
            f"conversations/{cid}/runs", json={"text": "blocked", "request_id": "after"}
        )
        assert blocked.status_code == 404
        again = publish(author, aid, j3)
        assert again.status_code == (409 if PROMOTE else 200)
        assert all(entry["id"] != aid for entry in user.get("agents"))
        print(
            "PASS publish after archive",
            again.status_code,
            "new run refused, absent from gallery",
        )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Runner()) as model,
    ):
        run(pg, Path(folder), model)
