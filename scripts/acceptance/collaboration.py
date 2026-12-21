"""A diamond dependency with two waits, one slot, scoped stop and a restart."""

import json
import secrets
import tempfile
from pathlib import Path

from harness import api, batch, call, model_server
from platform_recovery import identities
from postgres import connect, database, until


class Scenario:
    agent = None

    def delegate(self, key):
        return call(
            key,
            "start_agent_task",
            agent_id=self.agent,
            task=key.upper(),
            work_key=key,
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
            assert snapshots == [["cancelled", "waiting"], ["cancelled", "succeeded"]]
            return {"content": "VERIFIED"}
        if "LEFT" in user or "RIGHT" in user:
            key = "team-left" if "LEFT" in user else "team-right"
            if key not in seen:
                return call(key, "load_capability", id="collaboration")
            if "shared" not in seen:
                return self.delegate("shared")
            child = json.loads(seen["shared"])["task_id"]
            if "join" not in seen:
                return call("join", "wait_for_tasks", task_ids=[child])
            if "result" not in seen:
                assert "succeeded" in seen["join"]
                return call("result", "get_task_result", task_id=child)
            assert "OK_SHARED" in seen["result"]
            return {"content": "BRANCH_OK"}
        if "SHARED" in user:
            if "choice" in seen:
                assert "ACK_SHARED" in seen["choice"]
                return {"content": "OK_SHARED"}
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


def run(data, model, pg):
    env = {"ORCHMESH_MAX_ACTIVE_RUNS": "1", "ORCHMESH_MAX_TASKS_PER_ROOT": "4"}
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        agent = app(
            "agents",
            name="Branch",
            description="Shared work acceptance",
            instructions="Do your assigned part.",
            tools=["collaboration"],
        )["id"]
        model.scenario.agent = agent
        trial = app.start("TRIAL", "trial", agent_id="draft:" + agent)
        assert app.wait(*trial)["result"] == "READY"
        app(f"agents/{agent}/publish", confirm=True)
        cid, root = app.start("DIAMOND", "diamond")
        app.wait(cid, root, "waiting")

        def all_waiting():
            tasks = app.tasks(cid)
            if len(tasks) == 4 and all(t["status"] == "waiting" for t in tasks):
                return tasks

        tasks = until(all_waiting, "diamond paused")
        leaf = next(t for t in tasks if t["questions"])
        owner = leaf["parent_id"]
        links = db.execute(
            """SELECT caller_id, reused FROM delegation
               WHERE target_id=%s ORDER BY reused""",
            (leaf["id"],),
        ).fetchall()
        assert len(links) == 2 and links[0] == {"caller_id": owner, "reused": False}
        assert links[1]["reused"]
        other = links[1]["caller_id"]
        app(f"conversations/{cid}/stop", task_id=other)
        app.wait(cid, other, "cancelled")
        saved = identities(db, root)
        assert len(saved) == 4
        assert app.wait(cid, leaf["id"], "waiting")["questions"] == leaf["questions"]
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
            "PASS one shared assignment, cancelled only its second caller.", flush=True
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
        assert app.wait(cid, leaf["id"], "waiting")["questions"] == leaf["questions"]
        question = leaf["questions"][0]
        app(
            f"tasks/{leaf['id']}/answers",
            pause_id=question["pauseId"],
            call_id="choice",
            answer={"answers": [{"id": "code", "custom": "ACK_SHARED"}]},
        )
        assert app.wait(cid, root)["result"] == "VERIFIED"
        assert app.wait(cid, owner)["result"] == "BRANCH_OK"
        assert app.wait(cid, other, "cancelled")
        assert len(app.tasks(cid)) == 4
        assert model.actions[:3] == ["READY", "team-root", "left"]
        for branch in ("left", "right"):
            assert model.actions.count("team-" + branch) == 1
        assert model.actions.count("choice") == 1 and model.actions.count("result") == 1
        assert not db.execute(
            "SELECT 1 FROM pending_action WHERE resolved_at IS NULL"
        ).fetchall()
        print("PASS 4 tasks, 1 slot, 2 wait snapshots, 1 answer after recovery")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        run(Path(folder), model, pg)
