"""Compare administrator observations with real durable waits and a broken workflow."""

import asyncio
import secrets
import tempfile
from pathlib import Path

from agent_publication import reader, register
from dbos import DBOSClient
from harness import api, model_server
from platform_recovery import identities
from postgres import connect, database, until
from runtime_recovery import ask, submit


def respond(user, seen, body):
    if "PRIVATE_CITY" not in seen:
        return ask("PRIVATE_CITY")
    return {"content": "PRIVATE_RESULT"}


def scenario(data, model, dsn, db):
    admin, member = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    with api(data, model, admin, dsn) as app:
        asyncio.run(register(dsn, member))
        with reader(app, member) as user:
            assert user.client.get("admin/runtime").status_code == 403
        cid, tid = app.start("PRIVATE_PROMPT", "diagnostic-answer")
        (question,) = app.wait(cid, tid, "waiting")["actions"]
        assert app.diagnostic(tid)["severity"] == "normal"

    with api(data, model, admin, dsn) as app:
        until(lambda: identities(db, tid)[0]["recovery_attempts"] >= 2, "reclaim")
        row = app.diagnostic(tid)
        assert "PRIVATE_" not in str(row)
        assert row["status"] == "waiting" and row["severity"] == "normal"
        assert row["execution"]["status"] == "PENDING"
        assert row["pending"] == {"question": 1} and not row["model_active"]
        assert submit(app, tid, question, "East") == 200
        assert app.wait(cid, tid)["result"] == "PRIVATE_RESULT"
        until(lambda: app.diagnostic(tid)["execution"]["status"] == "SUCCESS", "finish")
        assert app.diagnostic(tid)["severity"] == "normal"
        assert app.get("admin/runtime")["total"] == 0
        assert "PRIVATE_" not in str(app.get("admin/runtime?scope=all"))
        print("PASS private durable wait, restart, completion and administrator access")

        cid, stopped = app.start("PRIVATE_STOP", "diagnostic-stop")
        app.wait(cid, stopped, "waiting")
        app(f"conversations/{cid}/stop", task_id=stopped)
        app.wait(cid, stopped, "cancelled")
        until(
            lambda: any(
                w["id"] == f"close/{stopped}" and w["status"] == "SUCCESS"
                for w in app.diagnostic(stopped)["closing"]
            ),
            "stop settled",
        )
        row = app.diagnostic(stopped)
        assert row["status"] == "cancelled" and row["severity"] == "normal"
        assert row["execution"]["status"] == "CANCELLED"
        print("PASS normal cancellation via close_tasks")

        # Deliberately interrupt DBOS alone on this disposable database.
        cid, broken = app.start("PRIVATE_BROKEN", "diagnostic-broken")
        waiting = app.wait(cid, broken, "waiting")
        client = DBOSClient(
            system_database_url=dsn.replace("postgresql://", "postgresql+psycopg://"),
            application_name="orchmesh",
        )
        try:
            client.cancel_workflow(broken)
        finally:
            client.destroy()
        before = identities(db, broken)
        assert before[0]["status"] == "CANCELLED"
        for _ in range(2):
            page = app.get("admin/runtime")
            assert page["total"] == 1
            (row,) = page["items"]
            assert row["task_id"] == broken and row["status"] == "waiting"
            assert row["execution"]["status"] == "CANCELLED"
            assert row["severity"] == "warning" and not row["closing"]
        assert identities(db, broken) == before
        assert app.wait(cid, broken, "waiting") == waiting
        assert len(model.requests) == 4
        print("PASS DBOS-only cancellation detected without task change or replay")

        cid, exhausted = app.start("PRIVATE_BUDGET", "diagnostic-budget")
        app.wait(cid, exhausted, "waiting")
        cid, old = app.start("PRIVATE_OLD", "diagnostic-version")
        app.wait(cid, old, "waiting")

    # Fault injection in the stopped, disposable fixture only. Simulate the
    # attempt budget and a previous application version. DBOS owns the outcome.
    db.execute(
        "UPDATE dbos.workflow_status SET recovery_attempts=101 "
        "WHERE workflow_uuid=%s AND status='PENDING'",
        (exhausted,),
    )
    db.execute(
        "UPDATE dbos.workflow_status SET application_version='orchmesh-v-old' "
        "WHERE workflow_uuid=%s AND status='PENDING'",
        (old,),
    )
    with api(data, model, admin, dsn) as app:
        until(
            lambda: (
                identities(db, exhausted)[0]["status"]
                == "MAX_RECOVERY_ATTEMPTS_EXCEEDED"
            ),
            "DBOS recovery budget",
        )
        row = app.diagnostic(exhausted)
        assert row["severity"] == "warning" and "耗尽" in row["summary"]
        row = app.diagnostic(old)
        assert row["severity"] == "warning" and "无法接手" in row["summary"]
        assert row["execution"]["status"] == "PENDING"
        assert len(model.requests) == 6
        print("PASS DBOS recovery budget exhausted and previous version excluded")


if __name__ == "__main__":
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        dsn, db = connect(*pg)
        with db, model_server(respond) as model:
            scenario(Path(folder), model, dsn, db)
