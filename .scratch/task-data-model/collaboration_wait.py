"""Run on the baseline or run with --variant inside the patched source copy."""

import json
import secrets
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from collaboration import batch
from harness import api, call, model_server
from postgres import connect, database, until


class Scenario:
    def __init__(self, variant):
        self.variant = variant
        self.agent = None
        self.refused = []
        self.denied = []
        self.snapshots = {}

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if user == "ROOT":
            if not seen:
                return batch(
                    *[
                        call(
                            key,
                            "start_agent_task",
                            agent_id=self.agent,
                            task=key,
                            work_key=key,
                        )
                        for key in "ABD"
                    ]
                )
            ids = {k: json.loads(seen[k])["task_id"] for k in "ABD"}
            if not self.variant and "join" not in seen:
                return call("join", "wait_for_tasks", task_ids=list(ids.values()))
            if "readA" not in seen:
                return batch(
                    *[
                        call("read" + k, "get_task_result", task_id=ids[k])
                        for k in "ABD"
                    ]
                )
            for key in ids:
                assert json.loads(seen["read" + key])["result"] == "DONE_" + key
            return {"content": "ALL_READ"}
        if user == "D":
            if "city" not in seen:
                return call(
                    "city",
                    "ask_user_question",
                    questions=[
                        {
                            "header": "city",
                            "question": "Where?",
                            "options": [{"label": "X"}, {"label": "Y"}],
                        }
                    ],
                )
            return {"content": "DONE_D"}
        assert user in ("A", "B")
        if "list" not in seen:
            return call("list", "list_agent_tasks")
        ids = {t["work_key"]: t["task_id"] for t in json.loads(seen["list"])["tasks"]}
        targets = [ids[k] for k in ("BD" if user == "A" else "A")]
        if "wait" not in seen:
            return call(
                "wait",
                "wait_for_tasks",
                task_ids=targets,
                mode="any" if user == "A" else "all",
            )
        snapshot = json.loads(seen["wait"])
        if "error" in snapshot:
            assert "循环等待" in snapshot["error"]
            self.refused.append(user)
            return {"content": "DONE_" + user}
        self.snapshots[user] = [t["status"] for t in snapshot["tasks"]]
        if "other" not in seen:
            return call("other", "get_task_result", task_id=targets[-1])
        assert "TASK_UNAVAILABLE" in seen["other"] and "DONE_" not in seen["other"]
        self.denied.append(user)
        return {"content": "DONE_" + user}


def exercise(folder, pg, model):
    scenario = model.scenario
    credentials = secrets.token_urlsafe(20)
    settings = {"ORCHMESH_MAX_ACTIVE_RUNS": "1"}
    dsn, db = connect(*pg)
    with db, api(folder, model, credentials, dsn, overrides=settings) as app:
        aid = app(
            "agents", name="Peer", instructions="Do one job.", tools=["collaboration"]
        )["id"]
        scenario.agent = aid
        assert app.wait(*app.start("TRIAL", "trial", agent_id="draft:" + aid))
        app(f"agents/{aid}/publish", confirm=True)
        cid, root = app.start("ROOT", "assignment")

        def settled():
            rows = app.tasks(cid)
            if len(rows) != 4 or any(
                t["status"] not in ("waiting", "succeeded") for t in rows
            ):
                return
            if scenario.variant:
                assert all(t["status"] == "waiting" for t in rows)
            elif not scenario.refused:
                return
            return next(t for t in rows if t["questions"])

        last = until(settled, "D awaiting user input")
        assert not db.execute(
            "SELECT 1 FROM delegation WHERE collected_at IS NOT NULL"
        ).fetchone()

    # Terminate and restart the application before answering D.
    dsn, db = connect(*pg)
    with db, api(folder, model, credentials, dsn, overrides=settings) as app:
        question = last["questions"][0]
        app(
            f"tasks/{last['id']}/answers",
            pause_id=question["pauseId"],
            call_id=question["callId"],
            answer={"answers": [{"id": "city", "selected": ["X"]}]},
        )
        assert app.wait(cid, root)["result"] == "ALL_READ"
        assert model.actions.count("city") == 1
        assert (
            db.execute(
                "SELECT count(*) AS n FROM delegation WHERE collected_at IS NOT NULL"
            ).fetchone()["n"]
            == 3
        )
        if scenario.variant:
            assert not scenario.refused and sorted(scenario.denied) == ["A", "B"]
            assert scenario.snapshots == {
                "A": ["waiting", "succeeded"],
                "B": ["succeeded"],
            }
        else:
            assert len(scenario.refused) == 1
        print(
            "PASS",
            "variant" if scenario.variant else "baseline",
            "refused",
            scenario.refused,
            "snapshots",
            scenario.snapshots,
            "sibling reads denied",
            scenario.denied,
            "root receipts",
            3,
        )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as directory,
        model_server(Scenario("--variant" in sys.argv)) as model,
    ):
        exercise(Path(directory), pg, model)
