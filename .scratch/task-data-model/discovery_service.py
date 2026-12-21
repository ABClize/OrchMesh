"""Run from a clean archive, with --baseline on the original tree.

The script uses an isolated DBOS app, local HTTP model and disposable PostgreSQL.
Both parallel callers must read a board without the stock task before requesting it.
"""

import json
import secrets
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from collaboration import batch
from harness import api, call, model_server
from platform_recovery import identities
from postgres import connect, database, docker, until


class Discovery:
    agent = None
    mode = None
    baseline = "--baseline" in sys.argv
    review = "--review" in sys.argv

    def start(self, call_id, text, title=None):
        if self.baseline:
            extra = {"work_key": title or call_id}
        else:
            extra = {"share_as": title} if title else {}
        return call(
            call_id, "start_agent_task", agent_id=self.agent, task=text, **extra
        )

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if not self.baseline:
            assert "work_key" not in json.dumps(body)
        if user.startswith("ROOT"):
            if self.mode == "join" and "first" not in seen:
                return self.start(
                    "first", "PRIVATE_NOTE_418 inventory", "库存 · 华东 · 今天"
                )
            if "A" not in seen:
                return batch(self.start("A", "A"), self.start("B", "B"))
            if "both" not in seen:
                ids = [json.loads(seen[k])["task_id"] for k in ("A", "B")]
                return call("both", "wait_for_tasks", task_ids=ids)
            assert [t["status"] for t in json.loads(seen["both"])["tasks"]] == [
                "succeeded"
            ] * 2
            return {"content": "DONE"}
        if user in ("A", "B"):
            if "list" not in seen:
                return call("list", "list_agent_tasks")
            rows = json.loads(seen["list"])["tasks"]
            if self.mode == "join":
                assert "PRIVATE_NOTE_418" not in json.dumps(body)
                options = [r for r in rows if r["can_reuse"]]
                assert (
                    len(options) == 1 and options[0]["share_as"] == "库存 · 华东 · 今天"
                )
                target = options[0]["task_id"]
                if "denied" not in seen:
                    return call("denied", "get_task_result", task_id=target)
                assert "TASK_UNAVAILABLE" in seen["denied"]
                if "submit" not in seen:
                    return call("submit", "reuse_agent_task", task_id=target)
                joined = json.loads(seen["submit"])
                assert joined["reused"] and joined["task_id"] == target
            elif "submit" not in seen:
                assert len(rows) <= 3 and not any(r.get("share_as") for r in rows)
                self.barrier.wait(timeout=15)
                prompt = "STOCK East"
                if self.mode == "phrasing" and user == "B":
                    prompt = "STOCK East."
                if self.mode == "region" and user == "B":
                    prompt = "STOCK West"
                label = "stock-" + user
                if self.mode == "region":
                    label = prompt
                if self.mode == "phrasing":
                    label = "East inventory" if user == "A" else "East stock"
                return self.start("submit", prompt, label)
            response = json.loads(seen["submit"])
            if "review_existing" in response:
                assert self.review and self.mode in ("phrasing", "region")
                options = response["review_existing"]
                assert len(options) == 1
                prior = options[0]
                if "decision" not in seen:
                    if self.mode == "phrasing":
                        assert prior["share_as"] in ("East inventory", "East stock")
                        return call(
                            "decision", "reuse_agent_task", task_id=prior["task_id"]
                        )
                    mine = "STOCK East" if user == "A" else "STOCK West"
                    assert prior["share_as"] != mine
                    return call(
                        "decision",
                        "start_agent_task",
                        agent_id=self.agent,
                        task=mine,
                        share_as=mine,
                        reviewed_task_ids=[prior["task_id"]],
                    )
                response = json.loads(seen["decision"])
                assert response["reused"] == (self.mode == "phrasing")
            target = response["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[target])
            if "read" not in seen:
                return call("read", "get_task_result", task_id=target)
            assert json.loads(seen["read"])["result"] == "STOCK_READY"
            return {"content": "COLLECTED"}
        assert user in (
            "STOCK East",
            "STOCK East.",
            "STOCK West",
            "PRIVATE_NOTE_418 inventory",
        ), user
        if "city" in seen:
            assert "EAST" in seen["city"]
            return {"content": "STOCK_READY"}
        return call(
            "city",
            "ask_user_question",
            questions=[
                {
                    "header": "city",
                    "question": "City?",
                    "options": [{"label": "East"}, {"label": "West"}],
                }
            ],
        )


def run(data, pg, model):
    scenario = model.scenario
    password = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    with db, api(data, model, password, dsn) as app:
        scenario.agent = app(
            "agents", name="Lab", instructions="Verify stock.", tools=["collaboration"]
        )["id"]
        assert (
            app.wait(*app.start("TRIAL", "trial", agent_id="draft:" + scenario.agent))[
                "result"
            ]
            == "READY"
        )
        app(f"agents/{scenario.agent}/publish", confirm=True)
        version = db.execute(
            "SELECT published_version FROM agent_definition WHERE id=%s",
            (scenario.agent,),
        ).fetchone()["published_version"]
    cases = (
        [("same", 2)]
        if scenario.baseline
        else [("same", 1), ("phrasing", 2), ("join", 1)]
    )
    if scenario.review:
        cases = [("same", 1), ("phrasing", 1), ("region", 2), ("join", 1)]
    for mode, expected in cases:
        scenario.mode = mode
        scenario.barrier = threading.Barrier(2)
        before = list(model.actions)
        dsn, db = connect(*pg)
        env = {
            "LAB_SHARED_VERSIONS": version,
            "ORCHMESH_MAX_ACTIVE_RUNS": "4",
            "ORCHMESH_MAX_TASKS_PER_ROOT": str(expected + 3),
        }
        with db, api(data, model, password, dsn, overrides=env) as app:
            cid, root = app.start("ROOT " + mode, mode)

            def frozen():
                tasks = app.tasks(cid)
                if len(tasks) == 3 + expected and all(
                    t["status"] == "waiting" for t in tasks
                ):
                    return {t["id"]: t["questions"][0] for t in tasks if t["questions"]}
                assert not any(t["status"] == "failed" for t in tasks), [
                    (t["status"], t["error"]) for t in tasks
                ]

            questions = until(frozen, "all participants paused", seconds=32)
            assert len(questions) == expected
            original = {row["id"]: row["pause_id"] for row in identities(db, root)}
            assert len(original) == 3 + expected
        docker("kill", pg[0])
        docker("start", pg[0])
        dsn, db = connect(*pg)
        with db, api(data, model, password, dsn, overrides=env) as app:
            until(
                lambda: (
                    {
                        r["id"]: r["pause_id"]
                        for r in identities(db, root)
                        if r["recovery_attempts"] >= 2 and r["status"] == "PENDING"
                    }
                    == original
                ),
                "DBOS reclaim",
            )
            for tid, q in questions.items():
                assert app.wait(cid, tid, "waiting")["questions"] == [q]
                app(
                    f"tasks/{tid}/answers",
                    pause_id=q["pauseId"],
                    call_id=q["callId"],
                    answer={"answers": [{"id": "city", "custom": "EAST"}]},
                )
            assert app.wait(cid, root)["result"] == "DONE"
            out = db.execute(
                """SELECT target_id,caller_id,reused,collected_at IS NOT NULL AS got
                FROM delegation WHERE target_id=ANY(%s)""",
                (list(questions),),
            ).fetchall()
            assert len(out) == (3 if mode == "join" else 2)
            assert sum(r["reused"] for r in out) == len(out) - expected
            assert len({r["caller_id"] for r in out if r["got"]}) == 2
            assert len(app.tasks(cid)) == expected + 3
            assert not db.execute(
                """SELECT 1 FROM pending_action p JOIN task t ON t.id=p.task_id
                WHERE t.root_id=%s AND p.resolved_at IS NULL""",
                (root,),
            ).fetchall()
            actions = model.actions[len(before) :]
            assert actions.count("city") == actions.count("STOCK_READY") == expected
            assert actions.count("COLLECTED") == 2
            assert actions.count("decision") == int(
                scenario.review and mode in ("phrasing", "region")
            )
            print(
                "PASS",
                mode,
                "stock tasks",
                expected,
                "reads",
                2,
                "extra decisions",
                actions.count("decision"),
                "restart OK",
                flush=True,
            )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Discovery()) as model,
    ):
        run(Path(folder), pg, model)
