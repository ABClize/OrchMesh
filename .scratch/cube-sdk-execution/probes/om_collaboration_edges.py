"""Regression probes for the current OrchMesh HTTP and collaboration paths.

Use the project's server interpreter. Only database() creates an isolated, disposable
cluster. The negative controls are intentional: update expectations after refactoring.
"""

import asyncio
import os
import sys
import tempfile
import uuid
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import httpx
from dbos import DBOS, DBOSClient, SetWorkflowID
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))

from orchmesh.config import Settings
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.security import create_access_token
from orchmesh.storage import Answer, Base, Task, TaskWait, User
from platform_recovery import connect, database

OWNER, OTHER = uuid.UUID(int=55), uuid.UUID(int=66)
QUESTION = [{"callId": "q", "questions": [{"id": "region", "question": "Where?"}]}]
BODY = {
    "call_id": "q",
    "answer": {"answers": [{"id": "region", "selected": ["north"]}]},
}


def row(name, parent=None, *, status="running", questions=None):
    return Task(
        id=name,
        owner_id=OWNER,
        request_id=name,
        conversation_id="thread",
        root_id="root" if parent else name,
        parent_id=parent,
        definition={},
        prompt=name,
        status=status,
        questions=questions or [],
    )


@DBOS.workflow()
async def inbox():
    return await DBOS.recv_async(topic="answer", timeout_seconds=25)


async def answer_checks(app, client):
    db = app.state.db
    secret = app.state.auth.secret

    def headers(user):
        return {"Authorization": "Bearer " + create_access_token(user, secret, 5)}

    async def stored(name):
        async with db.sessions() as s:
            return await s.get(Answer, name + ":q")

    with SetWorkflowID("split"):
        incoming = await DBOS.start_workflow_async(inbox)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers=headers(OWNER),
    ) as http:
        url = "/api/tasks/split/answers"
        assert (
            await http.post(url, json=BODY, headers=headers(OTHER))
        ).status_code == 404
        assert await stored("split") is None
        with patch.object(
            DBOS, "send_async", side_effect=ConnectionError("injected send failure")
        ) as blocked:
            response = await http.post(url, json=BODY)
            assert response.status_code == 500
            blocked.assert_awaited_once()
        assert (await stored("split")).answer == BODY["answer"]
        assert (await DBOS.get_workflow_status_async("split")).status == "PENDING"
        conflict = {"call_id": "q", "answer": {"answers": []}}
        assert (await http.post(url, json=conflict)).status_code == 409
        assert (await http.post(url, json=BODY)).status_code == 200
        assert await incoming.get_result() == BODY
        print(
            "HTTP answer: wrong owner 404, injected 500 with saved answer, conflict 409, identical retry woke workflow"
        )

    # Candidate: send from the same SQLAlchemy transaction on DBOS 3.3.0.
    with SetWorkflowID("joined"):
        second = await DBOS.start_workflow_async(inbox)
    for abort in [True, False]:
        async with db.sessions() as s:
            s.add(
                Answer(
                    id="joined:q", task_id="joined", call_id="q", answer=BODY["answer"]
                )
            )
            await s.flush()
            conn = await s.connection()
            marker = "rollback" if abort else "commit"
            await conn.run_sync(
                lambda sync, marker=marker: client.send_in_transaction(
                    sync, "joined", marker, topic="answer", idempotency_key="joined:q"
                )
            )
            if abort:
                await s.rollback()
                assert await stored("joined") is None
            else:
                await s.commit()
    assert await second.get_result() == "commit"
    assert (await stored("joined")).answer == BODY["answer"]
    print("single transaction: rollback discarded both, committed signal received")


async def wait_checks(app, root, left, right, leaf):
    protocol, db = app.state.manager.protocol, app.state.db
    before_clear, release = asyncio.Event(), asyncio.Event()
    original = protocol.statuses
    calls = 0

    async def observe(*args):
        nonlocal calls
        result = await original(*args)
        calls += 1
        if calls == 2:
            before_clear.set()
            await release.wait()
        return result

    async def active():
        async with db.sessions() as s:
            edges = (
                await s.scalars(select(TaskWait).where(TaskWait.waiter_id == root.id))
            ).all()
            return {w.dependency_id: w.mode for w in edges}

    # Hold the old collector after reading its result, immediately before its real DELETE.
    with patch.object(protocol, "statuses", side_effect=observe):
        old = asyncio.create_task(protocol.collect(root, ["done", "left"], "any"))
        try:
            await asyncio.wait_for(before_clear.wait(), 5)
            assert await active() == {"left": "any", "done": "any"}
            await protocol.attach_waits(root, ["left", "right"], "all")
            assert await active() == {"left": "all", "right": "all", "done": "any"}
        finally:
            release.set()
        assert (await old)["mode"] == "any"
    assert await active() == {"right": "all"}
    print("overlap: any(done,left) late cleanup erased left from all(left,right)")
    # left owns leaf. The final join is implicit until left tries to finish.
    await protocol.attach_waits(leaf, [right.id])
    await protocol.attach_waits(right, [left.id])
    try:
        await protocol.attach_waits(left, [leaf.id])
    except PlatformToolError as exc:
        assert exc.code == "COLLABORATION_WAIT_CYCLE"
    else:
        raise AssertionError("expected cycle rejection at final join")
    print("cycle: leaf -> right -> left admitted, left -> leaf rejected only at join")


async def terminal_checks(app):
    from orchmesh.platform import engine
    from orchmesh.storage import Conversation
    from sqlalchemy import update

    manager = app.state.manager
    db = app.state.db
    async with db.sessions.begin() as s:
        task = row("stopping")
        task.conversation_id = "stop-test"
        s.add_all(
            [row("projecting"), task, Conversation(id="stop-test", user_id=OWNER)]
        )
    statuses = []

    async def sync_fails_once(tid):
        async with db.sessions() as s:
            statuses.append((await s.get(Task, tid)).status)
        if len(statuses) == 1:
            raise RuntimeError("test projection unavailable")

    with (
        patch.object(engine, "_engine", manager),
        patch.object(manager.workspaces, "reclaim", return_value=True),
        patch.object(manager.protocol, "project", side_effect=sync_fails_once),
        patch.object(manager, "run", return_value={"phase": "completed", "events": []}),
    ):
        with SetWorkflowID("projecting"):
            execution = await DBOS.start_workflow_async(
                engine.execute_task, "projecting"
            )
        try:
            await execution.get_result()
        except RuntimeError as exc:
            assert "test projection unavailable" in str(exc)
        else:
            raise AssertionError("expected projection failure")
        assert statuses == ["completed", "failed"], statuses
        print(
            "after successful business commit: injected projection failure changed completed to failed"
        )

    # Keep a real workflow pending but pause its cancellation dispatch after the DB commit.
    with SetWorkflowID("stopping"):
        await DBOS.start_workflow_async(inbox)
    cancel = DBOS.cancel_workflow_async

    async def observe(tid):
        async with db.sessions.begin() as s:
            assert (await s.get(Task, tid)).status == "stopped"
            assert (await DBOS.get_workflow_status_async(tid)).status == "PENDING"
            guard = await s.execute(
                update(Task)
                .where(Task.id == tid, Task.status == "running", Task.revision == 0)
                .values(status="completed")
            )
            assert guard.rowcount == 0
        print(
            "stop: business stopped while DBOS still PENDING; conditional late publish rejected"
        )
        await cancel(tid)

    with (
        patch.object(DBOS, "cancel_workflow_async", side_effect=observe),
        patch.object(manager.workspaces, "reclaim", return_value=True),
    ):
        await manager.stop(OWNER, "stop-test")
    assert (await DBOS.get_workflow_status_async("stopping")).status == "CANCELLED"


async def run(dsn, tmp):
    # main.py creates a module-level app at import. Keep it entirely off the user's configuration.
    with (
        patch.dict(
            os.environ,
            {
                "PATH": os.environ["PATH"],
                "HOME": tmp,
                "ORCHMESH_DATA_DIR": tmp,
                "ORCHMESH_DATABASE_URL": dsn.replace(
                    "postgresql://", "postgresql+psycopg://"
                ),
            },
            clear=True,
        ),
        patch.dict(Settings.model_config, env_file=None),
    ):
        from orchmesh.main import app

    db = app.state.db
    assert Path(app.state.manager.settings.data_dir) == Path(tmp)
    assert db.engine.url.port == int(dsn.rsplit(":", 1)[-1].split("/")[0])
    async with db.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    root, left, right, leaf = (
        row("root"),
        row("left", "root"),
        row("right", "root"),
        row("leaf", "left"),
    )
    async with db.sessions.begin() as s:
        s.add_all(
            [
                User(id=u, email=f"u{u.int}@example.org", hashed_password="unused")
                for u in [OWNER, OTHER]
            ]
        )
        s.add_all(
            [
                root,
                left,
                right,
                leaf,
                row("done", "root", status="completed"),
                row("split", status="waiting", questions=QUESTION),
                row("joined", status="waiting", questions=QUESTION),
            ]
        )
    DBOS(
        config={
            "name": "edge-test",
            "system_database_url": dsn,
            "application_version": "edge-v1",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    DBOS.launch()
    client = DBOSClient(system_database_url=dsn, application_name="edge-test")
    try:
        async with asyncio.timeout(38):
            await answer_checks(app, client)
            await wait_checks(app, root, left, right, leaf)
            await terminal_checks(app)
    finally:
        client.destroy()
        await asyncio.to_thread(DBOS.destroy)
        await db.engine.dispose()


if __name__ == "__main__":
    print("dbos", version("dbos"))
    with (
        tempfile.TemporaryDirectory(prefix="om-domain-edge-") as tmp,
        database() as (container, pw),
    ):
        dsn, c = connect(container, pw)
        c.close()
        asyncio.run(run(dsn, tmp))
