"""Characterize the checkout's Task/DBOS mapping, using only a disposable PG.

Engine.run is scripted except for the answer handoff, which launches the
official DSH runtime with a deterministic model. No Cube or application data.
The stale message and projection failure assertions describe existing gaps.
"""

import asyncio
import os
import sys
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database

CASES = (
    "normal",
    "phase-failed",
    "expired",
    "exception",
    "sync-error",
    "answer",
    "old-message",
    "cancel-only",
)


async def observe(home, url, sql):
    from dbos import DBOS
    from orchmesh.config import Settings
    from orchmesh.platform.engine import Engine
    from orchmesh.storage import Answer, Base, Database, Task
    from question_handoff import segment

    config = Settings(
        _env_file=None,
        data_dir=home,
        ORCHMESH_DATABASE_URL=url.replace("postgresql://", "postgresql+psycopg://"),
    )
    assert config.database_url == url.replace("postgresql://", "postgresql+psycopg://")
    db = Database(config)
    async with db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    manager = Engine(db, config)
    received = {}
    segments = []
    projections = []

    class ProjectionFault:
        async def project(self, key):
            if key == "sync-error":
                # Observe the committed business state on a separate connection.
                projections.append(state(key)[0])
                if len(projections) == 1:
                    raise ConnectionError("intentional A2A projection fault")

    async def run(task_id, continuation, answer):
        # This represents the write normally performed in Engine._run.
        async with db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.status = "running"
        if task_id == "exception":
            raise RuntimeError("intentional Worker boundary error")
        result = {"events": [], "endSeqExclusive": 0}
        if task_id == "answer":
            if continuation:
                assert answer["call_id"] == segments[0]["questions"][0]["callId"]
            row = await segment(
                home, answer, segments[0]["startSeq"] if continuation else None
            )
            segments.append(row)
            return {**row, "events": []}
        if task_id in ("old-message", "cancel-only"):
            if not continuation:
                return dict(result, phase="question", questions=[{"callId": "current"}])
            received[task_id] = answer
            if not answer or answer.get("call_id") != "current":
                # The probe does not pretend an unmatched answer was accepted by DSH.
                return dict(result, phase="question", questions=[{"callId": "current"}])
        return dict(
            result,
            phase={"phase-failed": "failed", "expired": "waiting_message"}.get(
                task_id, "completed"
            ),
        )

    def state(key):
        row = sql.execute(
            "SELECT t.status AS task,w.status AS workflow FROM task t JOIN dbos.workflow_status w ON w.workflow_uuid=t.id WHERE t.id=%s",
            (key,),
        ).fetchone()
        return (row["task"], row["workflow"]) if row else None

    async def wait_until(predicate):
        async with asyncio.timeout(25):
            while not predicate():
                await asyncio.sleep(0.05)

    async def answer_in_transaction(rollback):
        call_id = segments[0]["questions"][0]["callId"]
        key = "answer:" + call_id
        payload = {
            "call_id": call_id,
            "answer": {"answers": [{"id": "format", "selected": ["Markdown"]}]},
        }
        async with db.sessions.begin() as session:
            session.add(Answer(id=key, task_id="answer", **payload))
            await session.flush()
            connection = await session.connection()
            await connection.run_sync(
                lambda sync: manager.client.send_in_transaction(
                    sync, "answer", payload, topic="answer", idempotency_key=key
                )
            )
            if rollback:
                raise InterruptedError("simulate transaction rollback")

    def counts():
        return tuple(
            sql.execute("""
            SELECT (SELECT count(*) FROM task_answer WHERE task_id='answer') AS answers,
                   (SELECT count(*) FROM dbos.notifications
                    WHERE destination_uuid='answer' AND topic='answer') AS notifications
        """)
            .fetchone()
            .values()
        )

    manager.run = run
    manager.protocol = ProjectionFault()
    await manager.start()
    try:
        owner = uuid.uuid4()
        async with db.sessions.begin() as session:
            for key in CASES:
                session.add(
                    Task(
                        id=key,
                        owner_id=owner,
                        request_id=key,
                        conversation_id=key,
                        root_id=key,
                        prompt="synthetic",
                        definition={},
                    )
                )
            await session.flush()
            conn = await session.connection()
            for key in CASES:
                await conn.run_sync(
                    lambda sync, k=key: manager.client.enqueue_in_transaction(
                        sync,
                        {
                            "workflow_name": "execute_task",
                            "queue_name": "agent-tasks",
                            "workflow_id": k,
                        },
                        k,
                    )
                )
        expected = {
            "normal": ("completed", "SUCCESS"),
            "phase-failed": ("failed", "SUCCESS"),
            "expired": ("waiting_message", "SUCCESS"),
            "exception": ("failed", "ERROR"),
            "sync-error": ("failed", "ERROR"),
        }
        expected.update({k: ("waiting", "PENDING") for k in CASES if k not in expected})
        await wait_until(lambda: all(state(k) == v for k, v in expected.items()))
        print("Worker phases -> Task, workflow", expected, flush=True)
        assert projections == ["completed", "failed"]
        print("Committed Task states in A2A projection", projections, flush=True)
        try:
            await answer_in_transaction(rollback=True)
        except InterruptedError:
            pass
        assert counts() == (0, 0) and state("answer") == ("waiting", "PENDING")
        await answer_in_transaction(rollback=False)
        assert counts() == (1, 1)
        print("Answer / DBOS notification counts: rollback 0/0, commit 1/1", flush=True)
        await DBOS.send_async(
            "old-message",
            {"call_id": "previous", "answer": {"answers": []}},
            topic="answer",
            idempotency_key="old-message:previous",
        )
        await DBOS.cancel_workflow_async("cancel-only")
        await wait_until(
            lambda: (
                state("answer") == ("completed", "SUCCESS")
                and "old-message" in received
                and state("old-message") == ("waiting", "PENDING")
                and state("cancel-only") == ("waiting", "CANCELLED")
            )
        )
        assert received["old-message"]["call_id"] == "previous"
        assert len(segments) == 2 and segments[0]["pid"] != segments[1]["pid"]
        assert segments[0]["sessionId"] == segments[1]["sessionId"]
        print(
            "current answer",
            state("answer"),
            "DBOS cancel alone",
            state("cancel-only"),
            "wrong ID forwarded to stub",
            received["old-message"]["call_id"],
            flush=True,
        )
        await DBOS.cancel_workflow_async("old-message")
    finally:
        await manager.close()
        await db.engine.dispose()


def main():
    with (
        tempfile.TemporaryDirectory(prefix="om-task-states-") as home,
        database() as (box, password),
    ):
        url, sql = connect(box, password)
        with sql:
            os.environ["DBOS__VMID"] = "task-state-probe"
            asyncio.run(observe(Path(home), url, sql))


if __name__ == "__main__":
    main()
