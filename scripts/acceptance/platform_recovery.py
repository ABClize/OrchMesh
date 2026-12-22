"""Kill Uvicorn/DBOS and the disposable PostgreSQL twice during a delegated question."""

import json
import secrets
import tempfile
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, docker, until


class Scenario:
    agent = None

    def __call__(self, user, seen, body):
        if "TRIAL_READY" in user:
            return {"content": "READY"}
        if "CHILD_VERIFY" in user:
            if "question" in seen:
                assert "CONFIRM_847" in seen["question"]
                return {"content": "CHILD_RESULT_847"}
            return call(
                "question",
                "ask_user_question",
                questions=[
                    {
                        "header": "choice",
                        "question": "Approval code?",
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    }
                ],
            )
        if "ROOT_VERIFY" in user:
            if "team" not in seen:
                return call("team", "load_capability", id="collaboration")
            if "delegate" not in seen:
                return call(
                    "delegate",
                    "start_agent_task",
                    agent_id=self.agent,
                    task="CHILD_VERIFY",
                    delivery="report",
                )
            child = json.loads(seen["delegate"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            assert "succeeded" in seen["wait"]
            if "read" not in seen:
                return call("read", "get_task_result", task_id=child)
            assert "CHILD_RESULT_847" in seen["read"]
            return {"content": "ROOT_RESULT_847"}
        raise AssertionError("unexpected prompt")


def identities(db, root):
    return db.execute(
        """select t.id, t.parent_id, i.session_key,t.version_id,t.pause_id,
        w.status,w.recovery_attempts
        from task t join task_input i on i.task_id=t.id
        join dbos.workflow_status w on w.workflow_uuid=t.id
        where root_id=%s order by t.parent_id nulls first""",
        (root,),
    ).fetchall()


def checkpoints(db, tid):
    return db.execute(
        """select function_id,function_name,output,completed_at_epoch_ms
        from dbos.operation_outputs where workflow_uuid=%s order by function_id""",
        (tid,),
    ).fetchall()


def scenario(data, model, container, secret):
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(container, secret)
    with db, api(data, model, admin, dsn) as app:
        draft = app(
            "agents",
            name="Recovery",
            description="Acceptance only",
            instructions="Check a receipt.",
            tools=[],
        )
        agent = draft["id"]
        model.scenario.agent = agent
        cid, trial = app.start_trial(draft, "TRIAL_READY")
        assert app.wait(cid, trial)["result"] == "READY"
        app.publish(agent, trial)
        cid, root = app.start("ROOT_VERIFY", "recovery-root")
        app.wait(cid, root, "waiting")
        rows = app.tasks(cid)
        assert len(rows) == 2
        child = rows[1]["id"]
        item = app.wait(cid, child, "waiting")
        assert item["actions"][0]["call_id"] == "question"
        before = identities(db, root)
        assert before[0]["session_key"] != before[1]["session_key"]
        assert all(r["status"] == "PENDING" for r in before)
        prefix = {
            tid: app.get(f"tasks/{tid}/history")["events"] for tid in (child, root)
        }
        saved = {tid: checkpoints(db, tid) for tid in (child, root)}
        assert all(saved.values())
        print(
            "Parent waiting, child asking. Interrupting application and database.",
            flush=True,
        )
    for stage in (1, 2):
        docker("kill", container)
        docker("start", container)
        dsn, db = connect(container, secret)
        with db, api(data, model, admin, dsn) as app:

            def reclaimed():
                rows = identities(db, root)
                if len(rows) == 2 and all(
                    r["recovery_attempts"] == stage + 1 and r["status"] == "PENDING"
                    for r in rows
                ):
                    return rows

            during = until(reclaimed, "workflow reclaim")
            for old, new in zip(before, during, strict=True):
                assert {**old, "recovery_attempts": stage + 1} == new
                assert all(c in checkpoints(db, new["id"]) for c in saved[new["id"]])
            assert app.start("ROOT_VERIFY", "recovery-root", cid)[1] == root
            question = app.wait(cid, child, "waiting")["actions"][0]
            assert question == item["actions"][0]
            if stage == 1:
                continue
            for _ in range(2):
                app(
                    f"tasks/{child}/answers",
                    pause_id=question["pause_id"],
                    call_id="question",
                    answer={
                        "kind": "question",
                        "answers": [{"id": "choice", "custom": "CONFIRM_847"}],
                    },
                )
            assert app.wait(cid, child)["result"] == "CHILD_RESULT_847"
            assert app.wait(cid, root)["result"] == "ROOT_RESULT_847"
            until(
                lambda: all(t["status"] == "SUCCESS" for t in identities(db, root)),
                "DBOS completion",
            )
            assert len(app.tasks(cid)) == 2
            for task_id in (child, root):
                history = app.get(f"tasks/{task_id}/history")["events"]
                assert history[: len(prefix[task_id])] == prefix[task_id]
                turns = [
                    e["data"]["turn"] for e in history if e["type"] == "turn/start"
                ]
                assert turns == [1, 2], turns
                endings = [
                    e["data"]["reason"]["kind"]
                    for e in history
                    if e["type"] == "turn/end"
                ]
                assert endings == ["deferred", "completed"]
            print("PASS resumed timeline retains its prefix and separates both turns")
            assert model.actions[:3] == ["READY", "team", "delegate"]
            # The child can ask before or after its parent starts waiting.
            assert sorted(model.actions[3:5]) == ["question", "wait"]
            assert model.actions[5:] == ["CHILD_RESULT_847", "read", "ROOT_RESULT_847"]
            assert not db.execute(
                "select 1 from pending_action where resolved_at is null"
            ).fetchall()
            print("PASS two PG and DBOS takeovers, 2 tasks, 8 model calls, 1 answer")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        scenario(Path(folder), model, *pg)
