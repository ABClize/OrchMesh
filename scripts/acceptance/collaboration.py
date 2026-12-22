"""Discover a task, share by ID or race to create, recover and stop each branch."""

import json
import secrets
import tempfile
import threading
from pathlib import Path

from harness import api, batch, call, model_server
from platform_recovery import identities
from postgres import connect, database, until
from runtime_recovery import ask, submit

EVIDENCE = "运费凭证 847"
ANSWER = "OK_SHARED" + "甲" * 1100 + EVIDENCE + "乙" * 1100 + "已复核"
LABEL = "华东仓运费凭证核验"


class Scenario:
    agent = None

    def __init__(self):
        self.preview = threading.Event()
        self.release = threading.Event()
        self.saved = None
        self.race = None
        self.share_answer = None

    def delegate(self, key, **options):
        return call(
            key,
            "start_agent_task",
            agent_id=self.agent,
            task=key.upper(),
            delivery="report",
            **options,
        )

    def assign(self, seen):
        if "list" not in seen:
            return call("list", "list_agent_tasks")
        rows = json.loads(seen["list"])["tasks"]
        assert "SHARED" not in seen["list"] and "Verification code" not in seen["list"]
        candidates = [row for row in rows if row.get("share_as") == LABEL]
        if candidates:
            (target,) = candidates
            assert (
                target["can_reuse"]
                and not target["assigned"]
                and not target["collected"]
            )
            assert "id" not in target
            child = target["task_id"]
            if "guess" not in seen:
                return call("guess", "get_task_result", task_id=child)
            assert "TASK_UNAVAILABLE" in seen["guess"]
            # The same public title with different instructions is only a hint.
            if "review" not in seen:
                return self.delegate("review", share_as=LABEL)
            review = json.loads(seen["review"])
            assert "task_id" not in review
            assert [c["task_id"] for c in review["candidates"]] == [child]
            if "shared" not in seen:
                return call("shared", "reuse_agent_task", task_id=child)
            joined = json.loads(seen["shared"])
            assert joined["reused"] and joined["task_id"] == child
            assert joined["parent_id"] == target["parent_id"]
        elif "shared" not in seen:
            if self.race:
                # Both branches must decide to create before either request arrives.
                self.race.wait(timeout=20)
            return self.delegate("shared", share_as=LABEL)
        return call(
            "result", "get_task_result", task_id=json.loads(seen["shared"])["task_id"]
        )

    def __call__(self, user, seen, body):
        if "TRIAL" in user:
            return {"content": "READY"}
        if "DIAMOND" in user:
            if "team-root" not in seen:
                return call("team-root", "load_capability", id="collaboration")
            if "left" not in seen:
                return batch(self.delegate("left"), self.delegate("right"))
            targets = [json.loads(seen[k])["task_id"] for k in ("left", "right")]
            if "first" not in seen:
                return batch(
                    call("first", "wait_for_tasks", task_ids=targets, mode="any"),
                    call("both", "wait_for_tasks", task_ids=targets, mode="all"),
                )
            snapshots = [
                sorted(row["status"] for row in json.loads(seen[key])["tasks"])
                for key in ("first", "both")
            ]
            if self.share_answer is not None:
                assert snapshots[1] == ["succeeded", "succeeded"]
                return {"content": "VERIFIED"}
            assert snapshots[1] == ["cancelled", "succeeded"]
            if not self.race:
                assert snapshots[0] == ["cancelled", "waiting"]
            return {"content": "VERIFIED"}
        if "LEFT" in user or "RIGHT" in user:
            key = "team-left" if "LEFT" in user else "team-right"
            if key not in seen:
                return call(key, "load_capability", id="collaboration")
            if "result" not in seen:
                return self.assign(seen)
            child = json.loads(seen["shared"])["task_id"]
            preview = json.loads(seen["result"])
            if self.share_answer is not None:
                if not self.share_answer and preview.get("error") == "TASK_UNAVAILABLE":
                    assert "ACK_SHARED" not in str(body)
                    return {"content": "UNAVAILABLE"}
                assert preview["result"] == "ACK_SHARED"
                return {"content": "RECEIVED"}
            assert preview["task_id"] == child
            if self.race:
                assert preview["status"] == "cancelled"
                assert preview["result"] is None and not preview["artifacts"]
                return {"content": "OWNER_STOPPED"}
            assert preview["preview"] and preview["result_chars"] == len(ANSWER)
            assert preview["result"].startswith("OK_SHARED")
            assert preview["result"].endswith("已复核")
            assert EVIDENCE not in seen["result"] and len(preview["result"]) <= 1400
            if not self.preview.is_set():
                self.saved = seen["result"]
                self.preview.set()
                assert self.release.wait(30)
                return {"content": "interrupted"}
            assert self.saved == seen["result"]
            start = preview["next_offset"]
            if "middle" not in seen:
                return call(
                    "middle", "get_task_result", task_id=child, offset=start, limit=600
                )
            page = json.loads(seen["middle"])
            assert page["result"] == ANSWER[start : start + 600]
            assert EVIDENCE in page["result"] and page["next_offset"] == start + 600
            return {"content": "BRANCH_OK"}
        if "SHARED" in user:
            if "choice" in seen:
                assert "ACK_SHARED" in seen["choice"]
                if self.share_answer is False and "followup" not in seen:
                    return ask("followup")
                if self.share_answer is not None:
                    return {"content": "ACK_SHARED"}
                return {"content": ANSWER}
            return call(
                "choice",
                "ask_user_question",
                questions=[
                    {
                        "header": "code",
                        "question": "Verification code?",
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    }
                ],
            )
        raise AssertionError("unexpected prompt")


def diamond(app, db, request_id):
    cid, root = app.start("DIAMOND", request_id)
    app.wait(cid, root, "waiting")

    def all_waiting():
        tasks = app.tasks(cid)
        if len(tasks) == 4 and all(t["status"] == "waiting" for t in tasks):
            return tasks

    tasks = until(all_waiting, "diamond paused")
    (leaf,) = [t for t in tasks if t["actions"]]
    assert leaf["actions"][0]["shared"] is True
    owner = leaf["parent_id"]
    links = db.execute(
        """SELECT caller_id, reused, collected_at FROM delegation
           WHERE target_id=%s ORDER BY reused""",
        (leaf["id"],),
    ).fetchall()
    created, joined = links
    assert created["caller_id"] == owner and not created["reused"] and joined["reused"]
    other = joined["caller_id"]
    assert all(r["collected_at"] is None for r in links)
    waits = db.execute(
        """SELECT task_id, call_id FROM pending_action
           WHERE task_id IN (%s,%s) AND kind='wait' AND resolved_at IS NULL""",
        (owner, other),
    ).fetchall()
    assert {(r["task_id"], r["call_id"]) for r in waits} == {
        (owner, "result"),
        (other, "result"),
    }
    return cid, root, leaf, owner, other


def run(data, model, pg):
    env = {"ORCHMESH_MAX_ACTIVE_RUNS": "1", "ORCHMESH_MAX_TASKS_PER_ROOT": "4"}
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        draft = app(
            "agents",
            name="Branch",
            description="Shared work acceptance",
            instructions="Do your assigned part.",
            tools=["collaboration"],
            shareable=True,
        )
        agent = draft["id"]
        model.scenario.agent = agent
        trial = app.start_trial(draft)
        assert app.wait(*trial)["result"] == "READY"
        app.publish(agent, trial[1])
        cid, root, leaf, owner, other = diamond(app, db, "diamond")
        assert model.actions.count("guess") == 1
        app(f"conversations/{cid}/stop", task_id=other)
        app.wait(cid, other, "cancelled")
        saved = identities(db, root)
        assert len(saved) == 4
        assert app.wait(cid, leaf["id"], "waiting")["actions"] == leaf["actions"]
        state = db.execute(
            """SELECT call_id, resolved_at is not null as done FROM pending_action
               WHERE task_id=%s""",
            (root,),
        ).fetchall()
        assert {r["call_id"]: r["done"] for r in state} == {
            "first": True,
            "both": False,
        }
        print(
            "PASS discovery without read access, reuse by ID, stopped only the joiner",
            flush=True,
        )

    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        until(
            lambda: (
                len(
                    [
                        t
                        for t in identities(db, root)
                        if t["recovery_attempts"] >= 2 and t["status"] == "PENDING"
                    ]
                )
                == 3
            ),
            "three active workflows recovered",
        )
        assert app.wait(cid, leaf["id"], "waiting")["actions"] == leaf["actions"]
        question = leaf["actions"][0]
        app(
            f"tasks/{leaf['id']}/answers",
            pause_id=question["pause_id"],
            call_id="choice",
            answer={
                "kind": "question",
                "answers": [{"id": "code", "custom": "ACK_SHARED"}],
            },
        )
        assert model.scenario.preview.wait(30)
        assert app.wait(cid, leaf["id"])["result"] == ANSWER
        collection = """SELECT caller_id, collected_at FROM delegation
                        WHERE target_id=%s AND collected_at IS NOT NULL"""
        saved_collection = db.execute(collection, (leaf["id"],)).fetchall()
        assert len(saved_collection) == 1 and saved_collection[0]["caller_id"] == owner
    # Interrupt the model after collecting the preview. The next process
    # must see the same preview and fetch the missing evidence just once.
    model.scenario.release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        assert app.wait(cid, root)["result"] == "VERIFIED"
        assert app.wait(cid, owner)["result"] == "BRANCH_OK"
        assert app.wait(cid, leaf["id"])["result"] == ANSWER
        assert db.execute(collection, (leaf["id"],)).fetchall() == saved_collection
        assert app.wait(cid, other, "cancelled")
        assert len(app.tasks(cid)) == 4
        assert model.actions[:3] == ["READY", "team-root", "left"]
        for branch in ("left", "right"):
            assert model.actions.count("team-" + branch) == 1
        assert model.actions.count("choice") == 1 and model.actions.count("result") == 2
        assert model.actions.count("middle") == 1
        assert not db.execute(
            "SELECT 1 FROM pending_action WHERE resolved_at IS NULL"
        ).fetchall()
        print("PASS 4 tasks, 1 slot, 2 wait snapshots, 1 answer after recovery")
        print(
            "PASS replayed preview, middle evidence, single collection and full archive"
        )

    env["ORCHMESH_MAX_ACTIVE_RUNS"] = "2"
    model.scenario.race = threading.Barrier(2)
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        cid, root, leaf, owner, other = diamond(app, db, "race")
        app(f"conversations/{cid}/stop", task_id=owner)
        app.wait(cid, owner, "cancelled")
        app.wait(cid, leaf["id"], "cancelled")
        assert app.wait(cid, other)["result"] == "OWNER_STOPPED"
        assert app.wait(cid, root)["result"] == "VERIFIED"
        assert not db.execute(collection, (leaf["id"],)).fetchall()
        assert len(app.tasks(cid)) == 4 and model.actions.count("choice") == 2
        print(
            "PASS concurrent starts shared one task, owner stop woke surviving caller"
        )

    # A private answer closes a waiting borrower's read immediately. Restart
    # with a second question still pending, then deliver only to the creator.
    env["ORCHMESH_MAX_ACTIVE_RUNS"] = "1"
    model.scenario.race = None
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        for share in (True, False):
            model.scenario.share_answer = share
            cid, root, leaf, owner, other = diamond(app, db, f"answer-{share}")
            question = leaf["actions"][0]
            app(
                f"tasks/{leaf['id']}/answers",
                pause_id=question["pause_id"],
                call_id=question["call_id"],
                answer={
                    "kind": "question",
                    "answers": [{"id": "code", "custom": "ACK_SHARED"}],
                    **({"share_answer": True} if share else {}),
                },
            )
            if share:
                assert app.wait(cid, root)["result"] == "VERIFIED"
                assert app.wait(cid, other)["result"] == "RECEIVED"
                assert len(db.execute(collection, (leaf["id"],)).fetchall()) == 2
                print("PASS explicit sharing keeps both collections")
        assert app.wait(cid, other)["result"] == "UNAVAILABLE"

        def second_question():
            item = app.get(f"tasks/{leaf['id']}")
            return next(
                (a for a in item["actions"] if a["call_id"] == "followup"), None
            )

        followup = until(second_question, "waiting privately")
        assert not followup["shared"]
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        assert app.wait(cid, leaf["id"], "waiting")["actions"] == [followup]
        assert submit(app, leaf["id"], followup, "East") == 200
        assert app.wait(cid, root)["result"] == "VERIFIED"
        assert app.wait(cid, owner)["result"] == "RECEIVED"
        (creator,) = db.execute(collection, (leaf["id"],)).fetchall()
        assert creator["caller_id"] == owner
        print("PASS private answer released borrower, only creator read after restart")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        run(Path(folder), model, pg)
