"""Six stop scopes with real service/DBOS, a local model and a disposable PG.

Run in an archive of the repository root with the project's Python environment.
The artificial gate makes A or B the first caller without relying on timing.
"""

import json
import secrets
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from collaboration import batch
from harness import api, call, model_server
from platform_recovery import identities
from postgres import connect, database, docker, until

ENV = {"ORCHMESH_MAX_ACTIVE_RUNS": "1", "ORCHMESH_MAX_TASKS_PER_ROOT": "4"}


def ask(key):
    return call(
        key,
        "ask_user_question",
        questions=[
            {
                "header": key,
                "question": "Release test gate?" if key == "gate" else "Which city?",
                "options": [{"label": "East"}, {"label": "West"}],
            }
        ],
    )


class Delivery:
    agent = None

    def assign(self, key):
        return call(
            key, "start_agent_task", agent_id=self.agent, task=key, work_key=key
        )

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if user.startswith("CASE "):
            first = user.split()[1]
            if first == "R":
                # R must see the admission of C before releasing A and B.
                if "C" not in seen:
                    return self.assign("C")
                if "A" not in seen:
                    return batch(self.assign("A"), self.assign("B"))
            else:
                if first not in seen:
                    return self.assign(first)
                if "gate" not in seen:
                    return ask("gate")
                second = "B" if first == "A" else "A"
                if second not in seen:
                    return self.assign(second)
            if "branches" not in seen:
                targets = [json.loads(seen[key])["task_id"] for key in ("A", "B")]
                return call("branches", "wait_for_tasks", task_ids=targets, mode="all")
            states = [t["status"] for t in json.loads(seen["branches"])["tasks"]]
            return {"content": "/".join(states)}
        if user in ("A", "B"):
            if "C" not in seen:
                return self.assign("C")
            target = json.loads(seen["C"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[target])
            if "get" not in seen:
                return call("get", "get_task_result", task_id=target)
            status = json.loads(seen["wait"])["tasks"][0]["status"]
            result = json.loads(seen["get"])
            assert result["status"] == status
            if status == "cancelled":
                assert not result.get("artifacts") and not result.get("result")
                return {"content": "SAW_STOP"}
            assert result["result"] == "IN_STOCK"
            return {"content": "GOT_STOCK"}
        assert user == "C"
        if "city" not in seen:
            return ask("city")
        assert "EAST" in seen["city"]
        return {"content": "IN_STOCK"}


def answer(app, tid, question):
    key = question["callId"]
    app(
        f"tasks/{tid}/answers",
        pause_id=question["pauseId"],
        call_id=key,
        answer={"answers": [{"id": key, "custom": "EAST"}]},
    )


def ready(app, cid, count):
    def waiting():
        rows = app.tasks(cid)
        if len(rows) == count and all(x["status"] == "waiting" for x in rows):
            return rows

    return until(waiting, f"{count} tasks waiting")


def calls(db, target):
    return db.execute(
        """SELECT caller_id, reused, collected_at IS NOT NULL AS collected
        FROM delegation WHERE target_id=%s""",
        (target,),
    ).fetchall()


def stop_case(app, db, first, stops):
    cid, root = app.start(f"CASE {first} {stops}", f"{first}-{stops}")
    if first != "R":
        rows = ready(app, cid, 3)
        gate = next(t for t in rows if t["id"] == root)["questions"][0]
        assert gate["callId"] == "gate"
        answer(app, root, gate)
    rows = ready(app, cid, 4)
    ids = {
        t["request_key"]: t["id"]
        for t in db.execute(
            """SELECT request_key, id FROM task
            WHERE root_id=%s AND parent_id IS NOT NULL""",
            (root,),
        )
    }
    ids["R"] = root
    shared = next(t for t in rows if t["id"] == ids["C"])
    assert shared["parent_id"] == ids[first]
    links = calls(db, ids["C"])
    expected = "RAB" if first == "R" else "AB"
    assert len(links) == len(expected)
    assert {r["caller_id"]: r["reused"] for r in links} == {
        ids[key]: key != first for key in expected
    }
    assert not any(r["collected"] for r in links)
    for key in stops:
        app(f"conversations/{cid}/stop", task_id=ids[key])
        app.wait(cid, ids[key], "cancelled")
    return cid, ids, shared["questions"][0]


def check_done(app, db, cid, ids, stopped, collectors):
    for key, tid in ids.items():
        state = "cancelled" if key in stopped else "succeeded"
        item = app.wait(cid, tid, state)
        if state == "succeeded" and key in "AB":
            assert item["result"] == ("SAW_STOP" if "C" in stopped else "GOT_STOCK")
    links = calls(db, ids["C"])
    assert {r["caller_id"] for r in links if r["collected"]} == {
        ids[key] for key in collectors
    }
    assert len(app.tasks(cid)) == 4
    assert not db.execute(
        """SELECT 1 FROM pending_action p JOIN task t ON p.task_id=t.id
        WHERE t.root_id=%s AND p.resolved_at IS NULL""",
        (ids["R"],),
    ).fetchall()


def run(data, model, pg):
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    held = []
    with db, api(data, model, admin, dsn, overrides=ENV) as app:
        agent = app(
            "agents",
            name="Ownership probe",
            instructions="Test stock.",
            tools=["collaboration"],
        )["id"]
        model.scenario.agent = agent
        assert (
            app.wait(*app.start("TRIAL", "trial", agent_id="draft:" + agent))["result"]
            == "READY"
        )
        app(f"agents/{agent}/publish", confirm=True)
        for first, stops, stopped in (
            ("A", "A", "AC"),
            ("R", "C", "C"),
            ("R", "R", "RABC"),
        ):
            cid, ids, _ = stop_case(app, db, first, stops)
            check_done(app, db, cid, ids, stopped, "")
            print(
                f"PASS {first} created C, stopped {stops}, cancelled {stopped}",
                flush=True,
            )
        for first, stops in (("B", "A"), ("R", "A"), ("R", "AB")):
            cid, ids, question = stop_case(app, db, first, stops)
            assert app.wait(cid, ids["C"], "waiting")["questions"] == [question]
            if stops == "AB":
                # Neither branch needs C anymore. R still owns its finalization.
                until(
                    lambda: db.execute(
                        """SELECT 1 FROM pending_action WHERE task_id=%s AND kind='join'
                    AND resolved_at IS NULL AND %s=ANY(depends_on)""",
                        (ids["R"], ids["C"]),
                    ).fetchone(),
                    "R waiting for C after both branches stopped",
                )
            held.append((first, stops, cid, ids, question))
        assert model.actions.count("city") == 6

    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=ENV) as app:
        for first, stops, cid, ids, question in held:
            active = {tid for key, tid in ids.items() if key not in stops}
            until(
                lambda: (
                    {
                        t["id"]
                        for t in identities(db, ids["R"])
                        if t["status"] == "PENDING" and t["recovery_attempts"] >= 2
                    }
                    == active
                ),
                "all surviving workflows recovered",
            )
            assert app.wait(cid, ids["C"], "waiting")["questions"] == [question]
            answer(app, ids["C"], question)
            readers = "B" if "B" not in stops else ""
            check_done(app, db, cid, ids, stops, readers)
            print(
                f"PASS {first} created C, stopped {stops}, recovered C, "
                f"collected by {readers or 'none'}",
                flush=True,
            )
        assert model.actions.count("city") == 6
        assert model.actions.count("IN_STOCK") == 3
        assert model.actions.count("GOT_STOCK") == 2
        assert model.actions.count("SAW_STOP") == 3
        print(
            "PASS six cases, one slot, six city questions, "
            "one application and PG restart"
        )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Delivery()) as model,
    ):
        run(Path(folder), model, pg)
