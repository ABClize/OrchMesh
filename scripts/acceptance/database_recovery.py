"""Test a PostgreSQL outage and rejected commits with a live API."""

import secrets
import tempfile
import threading
import time
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, docker, until


def respond(user, seen, body):
    if "next" in user:
        return {"content": "second"}
    if "ask" in seen:
        assert "AGREE" in seen["ask"]
        return {"content": "resumed"}
    return call(
        "ask",
        "ask_user_question",
        questions=[
            {
                "header": "option",
                "question": "Which?",
                "options": [{"label": "Yes"}, {"label": "No"}],
            }
        ],
    )


def inject_failures(db):
    # Deferred constraints fail only at COMMIT after the DBOS client has issued
    # its writes. An ordinary BEFORE trigger would not exercise this boundary.
    db.execute("""
        CREATE FUNCTION reject_commit() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'Rejected by test at commit';
        END;
        $$ LANGUAGE plpgsql
    """)
    db.execute("""
        CREATE CONSTRAINT TRIGGER reject_request
            AFTER INSERT ON task DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION reject_commit()
    """)
    db.execute("""
        CREATE CONSTRAINT TRIGGER reject_answer
            AFTER UPDATE ON pending_action DEFERRABLE INITIALLY DEFERRED
            FOR EACH ROW EXECUTE FUNCTION reject_commit()
    """)


def assert_commit_rejected(app, response):
    # An unhandled ASGI error can send 500 and then close a socket that
    # HTTPX has already returned to its pool. Reuse it immediately, no retries.
    assert response.status_code == 500
    stream = response.extensions["network_stream"]
    address = stream.get_extra_info("client_addr")
    after = app.client.get("health")
    assert after.status_code == 200
    assert (
        address
        and after.extensions["network_stream"].get_extra_info("client_addr") == address
    )
    assert len(response.headers["x-request-id"]) == 32
    assert response.json()["detail"] and "Rejected by test" not in response.text


def crash_during_model(app, model, pg):
    inflight = threading.Event()
    release = threading.Event()

    def blocked(user, seen, body):
        inflight.set()
        assert release.wait(30)
        return {"content": "committed after reconnection"}

    model.scenario = blocked
    cid, tid = app.start("reply", "inflight")
    try:
        assert inflight.wait(30)
        docker("kill", pg[0])
    finally:
        release.set()
    until(
        lambda: model.actions[-1] == "committed after reconnection",
        "provider response during outage",
    )
    docker("start", pg[0])
    _, conn = connect(*pg)
    conn.close()
    assert app.wait(cid, tid, seconds=45)["result"] == "committed after reconnection"
    assert model.actions.count("committed after reconnection") == 1
    assert len(app.get(f"conversations/{cid}")["messages"]) == 2
    print("PASS PostgreSQL offline during a model response, no repeated call")


def run(data, model, pg):
    dsn, db = connect(*pg)
    with db, api(data, model, secrets.token_urlsafe(24), dsn) as app:
        inject_failures(db)
        cid = app("conversations")["id"]
        response = app.client.post(
            f"conversations/{cid}/runs", json={"text": "approve", "request_id": "one"}
        )
        assert_commit_rejected(app, response)
        assert not db.execute("SELECT 1 FROM task").fetchone()
        assert not db.execute("SELECT 1 FROM task_input").fetchone()
        assert not db.execute("""
            SELECT 1 FROM dbos.workflow_status WHERE name='execute_task'
        """).fetchone()
        db.execute("DROP TRIGGER reject_request ON task")
        _, tid = app.start("approve", "one", cid)
        pending = app.wait(cid, tid, "waiting")["actions"][0]
        answer = {
            "call_id": pending["call_id"],
            "pause_id": pending["pause_id"],
            "answer": {
                "kind": "question",
                "answers": [{"id": "option", "custom": "AGREE"}],
            },
        }
        path = f"tasks/{tid}/answers"
        response = app.client.post(path, json=answer)
        assert_commit_rejected(app, response)
        assert not db.execute("""
            SELECT 1 FROM pending_action WHERE resolved_at IS NOT NULL
        """).fetchone()
        assert not db.execute(
            "SELECT 1 FROM dbos.notifications WHERE destination_uuid=%s", (tid,)
        ).fetchone()
        db.execute("DROP TRIGGER reject_answer ON pending_action")
        assert app.wait(cid, tid, "waiting")["actions"] == [pending]
        assert model.actions == ["ask"]
        print(
            "PASS failed admission and answer roll back their DBOS messages", flush=True
        )
        db.close()
        docker("kill", pg[0])
        docker("start", pg[0])
        recovered, conn = connect(*pg)
        with conn:
            assert recovered == dsn
            assert app.process.poll() is None
            assert app.wait(cid, tid, "waiting")["actions"] == [pending]
            # During reconnection a committed answer can miss LISTEN/NOTIFY.
            # DBOS 3.9 rechecks persisted messages every 60 s in this case.
            start = time.monotonic()
            app(path, **answer)
            rows = app.tasks(cid)
            assert rows[0]["actions"] == []
            assert app.wait(cid, tid, seconds=90)["result"] == "resumed"
            elapsed = time.monotonic() - start
            print(f"Answer to completion after database restart: {elapsed:.2f}s")
            app(path, **answer)
            assert app.start("approve", "one", cid)[1] == tid
            _, second = app.start("next", "two", cid)
            assert app.wait(cid, second)["result"] == "second"
            assert model.actions == ["ask", "resumed", "second"]
            assert (
                conn.execute("""
                SELECT count(*) AS n FROM pending_action WHERE resolved_at IS NOT NULL
            """).fetchone()["n"]
                == 1
            )
            print(
                "PASS database-only crash, replay-safe answer and next task", flush=True
            )
        crash_during_model(app, model, pg)


if __name__ == "__main__":
    with (
        database(keep_port=True) as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        run(Path(folder), model, pg)
