"""Reject receipt commits after local writes and DBOS enqueue."""

import secrets
import tempfile
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database

CASES = ("PREFERENCE", "DRAFT", "DELEGATE")


class Scenario:
    agent = None
    revision = None

    def __call__(self, user, seen, body):
        if "TRIAL" in user:
            return {"content": "READY"}
        if "CHILD" in user:
            return {"content": "CHILD_DONE"}
        if "write" in seen:
            return {"content": "DONE"}
        if "PREFERENCE" in user:
            return call("write", "remember_preference", content="Prefer short answers")
        if "DRAFT" in user:
            if "load" not in seen:
                return call("load", "load_capability", id="authoring")
            return call(
                "write",
                "save_agent_draft",
                id=self.agent,
                expected_revision=self.revision,
                description="Edited",
            )
        if "DELEGATE" in user:
            if "load" not in seen:
                return call("load", "load_capability", id="collaboration")
            return call(
                "write",
                "start_agent_task",
                agent_id=self.agent,
                task="CHILD",
                delivery="report",
            )
        raise AssertionError("Unexpected prompt")


def inject_failure(db):
    # Sequences survive rollback. Check the trigger fired even if a task failed
    # for some other reason before reaching the commit.
    db.execute("CREATE SEQUENCE faults")
    db.execute("""
        CREATE FUNCTION reject_receipt() RETURNS trigger AS $$
        BEGIN
            PERFORM nextval('faults');
            RAISE EXCEPTION 'Rejected receipt at commit';
        END;
        $$ LANGUAGE plpgsql
    """)
    db.execute("""
        CREATE CONSTRAINT TRIGGER reject_receipt AFTER INSERT ON task_operation
        DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reject_receipt()
    """)


def check_state(db, *, committed):
    row = db.execute("""
        SELECT
            (SELECT count(*) FROM memory) AS preferences,
            (SELECT count(*) FROM agent_definition
             WHERE draft->>'description'='Edited') AS edits,
            (SELECT count(*) FROM delegation) AS assignments,
            (SELECT count(*) FROM task WHERE parent_id IS NOT NULL) AS children,
            (SELECT count(*) FROM task_operation WHERE receipt IS NOT NULL) AS receipts,
            (SELECT count(*) FROM task_operation WHERE receipt IS NULL) AS unresolved,
            (SELECT count(*) FROM dbos.workflow_status w LEFT JOIN task t
             ON w.workflow_uuid=t.id WHERE w.name='execute_task' AND t.id IS NULL)
             AS orphan_workflows
    """).fetchone()
    assert row == {
        "preferences": int(committed),
        "edits": int(committed),
        "assignments": int(committed),
        "children": int(committed),
        "receipts": len(CASES) if committed else 0,
        "unresolved": 0,
        "orphan_workflows": 0,
    }, row


def run(data, model, pg):
    dsn, db = connect(*pg)
    with db, api(data, model, secrets.token_urlsafe(20), dsn) as app:
        draft = app("agents", name="Branch", instructions="Test", tools=[])
        agent = draft["id"]
        model.scenario.agent = agent
        trial = app.start_trial(draft)
        assert app.wait(*trial)["result"] == "READY"
        model.scenario.revision = app.publish(agent, trial[1])["revision"]
        inject_failure(db)
        for count, case in enumerate(CASES, 1):
            app.wait(*app.start(case, "reject-" + case), "failed")
            assert db.execute(
                "SELECT last_value FROM faults WHERE is_called"
            ).fetchone() == {"last_value": count}
            check_state(db, committed=False)
        print("PASS failed receipt commits roll back preferences, draft and delegation")

        db.execute("DROP TRIGGER reject_receipt ON task_operation")
        for case in CASES:
            assert app.wait(*app.start(case, "accept-" + case))["result"] == "DONE"
        check_state(db, committed=True)
        assert model.actions.count("CHILD_DONE") == 1
        print("PASS fresh calls commit once and only one child runs")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        run(Path(folder), model, pg)
