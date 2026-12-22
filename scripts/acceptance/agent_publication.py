"""Two users, an isolated PostgreSQL, DBOS restart and a scripted model."""

import asyncio
import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import httpx
from harness import API, api, call, model_server
from postgres import connect, database, docker
from runtime_recovery import ask, submit
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from orchmesh.accounts import UserCreate, create_account

EMAIL = "reader@example.com"
V1 = {"name": "Quote", "instructions": "V1_PRIVATE {{example}}", "tools": []}
V2 = {"name": "Rates", "instructions": "V2_PRIVATE", "tools": ["execution"]}


async def register(dsn, password):
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await create_account(session, UserCreate(email=EMAIL, password=password))
    finally:
        await engine.dispose()


@contextmanager
def reader(app, password):
    with httpx.Client(base_url=app.client.base_url, trust_env=False) as client:
        login = client.post(
            "login/access-token", data={"username": EMAIL, "password": password}
        )
        login.raise_for_status()
        client.headers["Authorization"] = "Bearer " + login.json()["access_token"]
        yield API(client, app.process)


def respond(user, seen, body):
    if "/manual-rate" in user and "guide" not in seen:
        return call("guide", "read", path="/skills/manual-rate/SKILL.md")
    if "UPGRADED" in user:
        if "load" not in seen:
            return call("load", "load_capability", id="workspace")
        return {"content": "NEW_ANSWER"}
    if "PAUSE" in user:
        return ask("city") if "city" not in seen else {"content": "OLD_ANSWER"}
    return {"content": "READY"}


def version(db, tid):
    return db.execute("SELECT version_id FROM task WHERE id=%s", (tid,)).fetchone()[
        "version_id"
    ]


def reject_run(app, cid, status=409):
    r = app.client.post(
        f"conversations/{cid}/runs", json={"text": "NEW", "request_id": f"new-{cid}"}
    )
    assert r.status_code == status, r.status_code


def edit(author, state, draft):
    r = author.client.put(
        f"agents/{state['id']}", json={**draft, "expected_revision": state["revision"]}
    )
    r.raise_for_status()
    return r.json()


def first_publication(author, user, db, model):
    skill = author.client.post(
        "skills/upload",
        files={
            "file": (
                "SKILL.md",
                b"---\nname: manual-rate\ndescription: Manual rate\n"
                b"disable-model-invocation: true\n---\nUse the current rate.",
            )
        },
    )
    skill.raise_for_status()
    binding = {k: skill.json()[k] for k in ("id", "revision")}
    draft = author("agents", **V1, skills=[binding])
    path = f"agents/{draft['id']}"
    private = author("context/memory", content="PRIVATE_PREFERENCE")
    cid, plain = author.start_trial(draft, "PRIVATE_EXAMPLE", "plain")
    assert author.wait(cid, plain)["result"] == "READY"
    assert "PRIVATE_PREFERENCE" not in str(model.requests[-1])
    assert "manual-rate" not in str(model.requests[-1])
    assert V1["instructions"] in str(model.requests[-1])
    author.client.delete(f"context/memory/{private['id']}").raise_for_status()

    current = author.get(path)
    assert current["candidate_version"] == version(db, plain)
    assert edit(author, current, current["draft"])["revision"] == current["revision"]
    selected = author(
        "conversations", agent_id=draft["id"], trial_revision=current["revision"]
    )["id"]
    menu = author(
        f"conversations/{selected}/runs",
        text="/manual-rate",
        skills=[binding],
        request_id="menu",
    )["id"]
    assert author.wait(selected, menu)["result"] == "READY"
    assert version(db, menu) == current["candidate_version"]
    assert "Use the current rate." in str(model.requests[-1])
    previews = {t["id"]: t for t in author.get(path)["successful_trials"]}
    assert set(previews) == {plain, menu}
    assert previews[plain]["tools"] == []
    assert previews[menu] == {
        "id": menu,
        "conversation_id": selected,
        "prompt": "/manual-rate",
        "result": "READY",
        "model": "local-model",
        "tools": ["read"],
        "failed_tools": [],
    }
    proof = {"trial_task_id": menu, "expected_revision": current["revision"]}
    assert user.client.get(path).status_code == 404
    assert user.client.post(f"{path}/publish", json=proof).status_code == 404
    assert (
        user.client.post(
            "conversations",
            json={"agent_id": draft["id"], "trial_revision": current["revision"]},
        ).status_code
        == 404
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(lambda _: author(f"{path}/publish", **proof), range(4)))
    live = replies[0]
    assert {r["published_version"] for r in replies} == {version(db, menu)}
    assert {r["revision"] for r in replies} == {current["revision"] + 1}
    (row,) = db.execute(
        "SELECT id, accepted_trial_task_id, published_at FROM agent_version "
        "WHERE agent_id=%s",
        (draft["id"],),
    ).fetchall()
    assert row["id"] == live["published_version"] and row["published_at"]
    assert row["accepted_trial_task_id"] == menu
    other = {**proof, "trial_task_id": plain}
    assert author.client.post(f"{path}/publish", json=other).status_code == 409
    (public,) = user.get("agents")
    assert set(public) == {
        "id",
        "name",
        "description",
        "tools",
        "shareable",
        "published_version",
    }
    assert public["name"] == V1["name"] and public["published_version"] == row["id"]
    print(
        "PASS manual Skill, private trial, exact version and 4 concurrent confirmations"
    )
    return live, cid


def second_publication(author, user, db, live, trial_cid):
    path = f"agents/{live['id']}"
    resource = author("context/knowledge", title="Rates", content="RATE_ONE")["id"]
    draft = edit(author, live, {**V2, "knowledge_ids": [resource]})
    assert draft["candidate_version"] is None
    assert user.get("agents")[0]["name"] == V1["name"]
    assert (
        author.client.put(
            path, json={**V1, "expected_revision": live["revision"]}
        ).status_code
        == 409
    )
    reject_run(author, trial_cid)
    test = author.start_trial(draft, "RATE", "v2")
    author.wait(*test)
    current = author.get(path)
    proof = {"expected_revision": current["revision"], "trial_task_id": test[1]}
    author.client.put(
        f"context/knowledge/{resource}", json={"title": "Rates", "content": "RATE_TWO"}
    ).raise_for_status()
    assert author.client.post(f"{path}/publish", json=proof).status_code == 409
    reject_run(author, test[0])
    later = author.start_trial(current, "UPDATED_RATE", "v2-retry")
    author.wait(*later)
    assert version(db, later[1]) != version(db, test[1])
    assert author.client.post(f"{path}/publish", json=proof).status_code == 409
    assert author.get(path)["published_version"] == live["published_version"]
    print("PASS stale draft, stale trial window and changed resource refused")
    return author.publish(live["id"], later[1])


def check_upgrade(user, model, db, root, cid, question, first, latest):
    assert user.wait(cid, root, "waiting")["actions"] == [question]
    assert user.start("PAUSE", "old-root", cid) == (cid, root)
    assert submit(user, root, question, "East") == 200
    assert user.wait(cid, root)["result"] == "OLD_ANSWER"
    assert version(db, root) == first
    assert V1["instructions"] in str(model.requests[-1])
    assert V2["instructions"] not in str(model.requests[-1])
    assert user.get(f"tasks/{root}/effective-prompt") == {
        "available": False,
        "snapshot": None,
    }

    aid, new = latest["id"], latest["published_version"]
    fork = user(f"conversations/{cid}/fork", source_task_id=root)
    assert fork["agent_version"] == first
    before = len(model.requests)
    reject_run(user, cid)
    reject_run(user, fork["id"])
    endpoint = f"conversations/{cid}/upgrade"
    stale = {"expected_published_version": first}
    assert user.client.post(endpoint, json=stale).status_code == 409
    assert (
        user.client.post("conversations", json={"agent_id": aid, **stale}).status_code
        == 409
    )
    assert len(model.requests) == before
    memory = user("context/memory", content="OLD_PREFERENCE", agent_id=aid)
    blank = user(
        "conversations",
        agent_id=aid,
        expected_published_version=new,
        memory_enabled=False,
    )["id"]
    assert user.wait(*user.start("FRESH", "fresh", blank))["result"] == "READY"
    assert not any(
        s in str(model.requests[-1])
        for s in ("OLD_ANSWER", "PRIVATE_EXAMPLE", "prior.txt", "OLD_PREFERENCE")
    )
    user.client.delete(f"context/memory/{memory['id']}").raise_for_status()
    assert user(endpoint, expected_published_version=new)["agent_version"] == new
    # Another browser can still be displaying the old page after consent.
    runs = f"conversations/{cid}/runs"
    assert user(runs, text="PAUSE", request_id="old-root", **stale)["id"] == root
    pending = {"text": "UPGRADED", "request_id": "v2-root"}
    assert user.client.post(runs, json={**pending, **stale}).status_code == 409
    task = user(runs, **pending, expected_published_version=new)["id"]
    assert user.wait(cid, task)["result"] == "NEW_ANSWER"
    assert version(db, task) == new
    assert all(
        x in str(model.requests[-1])
        for x in ("OLD_ANSWER", "prior.txt", "run_command", V2["instructions"])
    )
    print("PASS V1 restored. V2 requires consent before inheriting history or files")


def run(pg, folder, model):
    admin, password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    dsn, db = connect(*pg)
    with db, api(folder, model, admin, dsn) as author:
        asyncio.run(register(dsn, password))
        with reader(author, password) as user:
            live, trial_cid = first_publication(author, user, db, model)
            cid = user("conversations", agent_id=live["id"])["id"]
            user.client.post(
                f"conversations/{cid}/inputs", files={"file": ("prior.txt", b"INPUT")}
            ).raise_for_status()
            _, root = user.start("PAUSE", "old-root", cid)
            (question,) = user.wait(cid, root, "waiting")["actions"]
            latest = second_publication(author, user, db, live, trial_cid)
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(folder, model, admin, dsn) as author, reader(author, password) as user:
        check_upgrade(
            user, model, db, root, cid, question, live["published_version"], latest
        )
        path = f"agents/{live['id']}"
        offline = author(f"{path}/unpublish", expected_revision=latest["revision"])
        assert not offline["published_version"] and not offline["candidate_version"]
        assert not user.get("agents")
        reject_run(user, cid, 404)
        assert user.start("PAUSE", "old-root", cid) == (cid, root)
        proof = db.execute(
            "SELECT accepted_trial_task_id FROM agent_version WHERE id=%s",
            (latest["published_version"],),
        ).fetchone()
        r = author.client.post(
            f"{path}/publish",
            json={
                "trial_task_id": proof["accepted_trial_task_id"],
                "expected_revision": latest["revision"] - 1,
            },
        )
        assert r.status_code == 409
        trial = author.start_trial(offline, "RELIST", "again")
        author.wait(*trial)
        resumed = author.publish(live["id"], trial[1])
        assert resumed["published_version"] != latest["published_version"]
        author.client.delete(
            path, params={"expected_revision": resumed["revision"]}
        ).raise_for_status()
        assert not user.get("agents")
        assert user.client.get(f"{path}/comments").status_code == 404
        print("PASS delisting blocks new work and replay. Relisting requires retrial")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        run(pg, Path(folder), model)
