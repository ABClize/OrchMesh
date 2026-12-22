"""Compare administrator observations with real durable waits and a broken workflow."""

import asyncio
import os
import secrets
import tempfile
from pathlib import Path
from unittest.mock import patch

from agent_publication import reader, register
from collaboration import Scenario, diamond
from dbos import DBOSClient
from harness import api, model_server, service_env
from platform_recovery import identities
from postgres import connect, database, until
from runtime_recovery import ask, running, submit


def respond(user, seen, body):
    if "PRIVATE_CITY" not in seen:
        return ask("PRIVATE_CITY")
    return {"content": "PRIVATE_RESULT"}


async def interrupt_stop(admin, cid, root, leaf, owner, other):
    from orchmesh.main import create_app

    app = create_app()
    manager = app.state.manager
    release = manager.sandboxes.release
    blocked = asyncio.Event()

    async def missing_proof(tid, token, *, save):
        if tid == leaf:
            blocked.set()
            return None
        return await release(tid, token, save=save)

    with patch.object(manager.sandboxes, "release", missing_proof):
        async with running(app, admin) as client:
            # The creator still has an unwinding invocation. Its child has no
            # exit proof. Neither should delay the other branch's shutdown.
            async with manager.model_run(owner):
                path = f"conversations/{cid}"
                for tid in (leaf, root, root):
                    r = await client.post(f"{path}/stop", json={"task_id": tid})
                    assert r.raise_for_status().json()["status"] == "cancelling"
                async with asyncio.timeout(10):
                    await blocked.wait()
                    while True:
                        response = await client.get(f"{path}/tasks")
                        rows = response.raise_for_status().json()
                        states = {t["id"]: t["status"] for t in rows}
                        if states[other] == "cancelled":
                            page = await client.get(f"admin/runtime?task_id={leaf}")
                            (row,) = page.raise_for_status().json()["items"]
                            if {w["id"] for w in row["closing"]} == {
                                f"close/{leaf}",
                                f"close/{root}/{leaf}",
                            }:
                                break
                        await asyncio.sleep(0.1)
                assert states == {
                    leaf: "cancelling",
                    owner: "cancelling",
                    root: "cancelling",
                    other: "cancelled",
                }, states
                return next(t["revision"] for t in rows if t["id"] == other)


def stop_recovery(data, model, dsn, db):
    admin = secrets.token_urlsafe(24)
    limits = {"ORCHMESH_MAX_ACTIVE_RUNS": "1"}
    with api(data, model, admin, dsn, overrides=limits) as app:
        draft = app(
            "agents",
            name="Branch",
            description="Stop recovery",
            instructions="Do your assigned part.",
            tools=["collaboration"],
            shareable=True,
        )
        model.scenario.agent = draft["id"]
        trial = app.start_trial(draft)
        assert app.wait(*trial)["result"] == "READY"
        app.publish(draft["id"], trial[1])
        cid, root, leaf, owner, other = diamond(app, db, "stop-recovery")
    count = len(model.requests)
    with patch.dict(os.environ, service_env(data, model, admin, dsn), clear=True):
        settled = asyncio.run(
            interrupt_stop(admin, cid, root, leaf["id"], owner, other)
        )
    with api(data, model, admin, dsn) as app:
        app.wait(cid, root, "cancelled")
        tasks = {t["id"]: t for t in app.tasks(cid)}
        assert tasks[other]["revision"] == settled
        assert all(row["status"] == "cancelled" for row in tasks.values())
        for tid in (leaf["id"], owner, other, root):
            expected = {f"close/{root}" if tid == root else f"close/{root}/{tid}"}
            if tid == leaf["id"]:
                expected.add(f"close/{tid}")
            until(
                lambda: (
                    {
                        w["id"]
                        for w in app.diagnostic(tid)["closing"]
                        if w["status"] == "SUCCESS"
                    }
                    == expected
                ),
                "recovered stop",
            )
        assert len(model.requests) == count
        print("PASS sibling released, overlapping stops recovered, parent settled last")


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
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        dsn, db = connect(*pg)
        with db, model_server(Scenario()) as model:
            stop_recovery(Path(folder), model, dsn, db)
