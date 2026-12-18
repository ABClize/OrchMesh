"""Isolated DBOS replay experiment. Only PostgreSQL uses Docker. All Cube operations are synthetic."""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database

CASES = ("bound", "unknown-create", "unknown-command", "unsafe", "publish", "cancel")


async def run_worker():
    from dbos import DBOS
    from orchmesh.config import Settings
    from orchmesh.platform.engine import Engine
    from orchmesh.storage import Base, Database, Task

    stage = os.environ["PROBE_STAGE"]
    home = Path(os.environ["HOME"])
    settings = Settings(_env_file=None, data_dir=home / "workspace")
    db = Database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    manager = Engine(db, settings)

    def event(task_id, action):
        # A separate commit models effects visible even after a process crash.
        with psycopg.connect(os.environ["PROBE_URL"]) as conn:
            conn.execute(
                "INSERT INTO probe VALUES (%s,%s,%s)", (stage, task_id, action)
            )

    def seen(task_id, action):
        with psycopg.connect(os.environ["PROBE_URL"]) as conn:
            return (
                conn.execute(
                    "SELECT 1 FROM probe WHERE task=%s AND action=%s", (task_id, action)
                ).fetchone()
                is not None
            )

    async def release(task_id):
        event(task_id, "release")
        if stage == "first" and task_id == "publish":
            # Task committed. DBOS still has not recorded the publish step.
            await asyncio.Event().wait()

    async def run(task_id, continuation, answer):
        event(task_id, "run")
        if task_id == "overlap":
            if not seen(task_id, "first-held"):
                event(task_id, "first-held")
                while not (home / "allow-old").exists():
                    await asyncio.sleep(0.1)
                event(task_id, "late-external-effect")
                await asyncio.Event().wait()
            event(task_id, "new-external-effect")
        if task_id == "unsafe":
            event(task_id, "effect")
        elif task_id == "bound":
            if seen(task_id, "bound-to-fake-A"):
                event(task_id, "reuse-fake-A")
            else:
                event(task_id, "create")
                event(task_id, "bound-to-fake-A")
        elif task_id in ("unknown-create", "unknown-command"):
            if seen(task_id, "sent"):
                event(task_id, "blocked")
                await asyncio.Event().wait()
            event(task_id, "sent")
            event(task_id, "create" if task_id == "unknown-create" else "effect")
        elif task_id == "cancel":
            event(task_id, "external-active")
            try:
                await asyncio.Event().wait()
            finally:
                event(task_id, "local-finally")
        if stage == "first" and task_id != "publish":
            event(task_id, "ready")
            await asyncio.Event().wait()
        return {"phase": "completed", "events": [], "endSeqExclusive": 0}

    manager.run = run
    manager.sandboxes.release = release
    await manager.start()
    if stage in ("first", "old"):
        batch = CASES if stage == "first" else ("overlap",)
        owner = uuid.uuid4()
        async with db.sessions.begin() as session:
            for task_id in batch:
                session.add(
                    Task(
                        id=task_id,
                        owner_id=owner,
                        request_id=task_id,
                        conversation_id=task_id,
                        root_id=task_id,
                        session_id=task_id,
                        session_start_seq=0,
                        prompt="synthetic",
                        definition={},
                        status="running",
                    )
                )
            await session.flush()
            conn = await session.connection()
            for task_id in batch:
                await conn.run_sync(
                    lambda sync, tid=task_id: manager.client.enqueue_in_transaction(
                        sync,
                        {
                            "workflow_name": "execute_task",
                            "queue_name": "agent-tasks",
                            "workflow_id": tid,
                        },
                        tid,
                    )
                )
    if stage == "first":
        while not seen("cancel", "external-active"):
            await asyncio.sleep(0.1)
        await DBOS.cancel_workflow_async("cancel")
    (home / ("boot-" + stage)).touch()
    while not (home / "finish").exists():
        await asyncio.sleep(0.1)
    await manager.close()
    await db.engine.dispose()


def main():
    with (
        tempfile.TemporaryDirectory(prefix="om-replay-") as folder,
        database() as (box, password),
    ):
        root = Path(folder)
        dsn, db = connect(box, password)
        db.execute("CREATE TABLE probe (stage text, task text, action text)")

        def count(task, action):
            return db.execute(
                "SELECT count(*) n FROM probe WHERE task=%s AND action=%s",
                (task, action),
            ).fetchone()["n"]

        def statuses():
            rows = db.execute(
                "SELECT workflow_uuid AS id, status, recovery_attempts, executor_id "
                "FROM dbos.workflow_status WHERE workflow_uuid=ANY(%s) ORDER BY 1",
                (list(CASES),),
            ).fetchall()
            return {r["id"]: r["status"] for r in rows}

        def wait(proc, fn, timeout=40):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if proc.poll() is not None:
                    break
                if fn():
                    return
                time.sleep(0.12)
            print("rows:", db.execute("SELECT * FROM probe").fetchall())
            raise RuntimeError("Stage failed or timed out")

        def start(stage, executor="local"):
            env = {
                "HOME": folder,
                "PATH": os.environ["PATH"],
                "PROBE_URL": dsn,
                "DBOS__VMID": executor,
                "PROBE_STAGE": stage,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(ROOT / "apps/server/src"),
                "ORCHMESH_DATABASE_URL": dsn.replace(
                    "postgresql://", "postgresql+psycopg://"
                ),
            }
            log = root / (stage + ".log")
            with log.open("wb") as stream:
                return subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "worker"],
                    env=env,
                    cwd=folder,
                    stdout=stream,
                    stderr=stream,
                )

        def steps():
            return [
                (r["workflow_uuid"], r["function_name"])
                for r in db.execute(
                    "SELECT workflow_uuid,function_name FROM dbos.operation_outputs "
                    "WHERE workflow_uuid=ANY(%s) ORDER BY workflow_uuid, function_id",
                    (list(CASES),),
                ).fetchall()
            ]

        proc = other = None
        try:
            proc = start("first")
            wait(
                proc,
                lambda: (
                    all(count(t, "ready") == 1 for t in CASES[:4])
                    and count("publish", "release") == 1
                    and count("cancel", "local-finally") == 1
                ),
            )
            assert statuses()["cancel"] == "CANCELLED"
            assert steps() == [("publish", "run_session")], steps()
            print("Before SIGKILL:", statuses(), steps(), flush=True)
            proc.kill()
            proc.wait(timeout=8)
            proc = start("wrong-executor", "other-worker")
            wait(proc, lambda: (root / "boot-wrong-executor").exists())
            time.sleep(1.5)
            assert all(count(t, "run") == 1 for t in CASES)
            print("Other executor:", statuses(), flush=True)
            (root / "finish").touch()
            proc.wait(timeout=12)
            (root / "finish").unlink()
            proc = start("restart")
            wait(
                proc,
                lambda: (
                    count("unknown-create", "blocked") == 1
                    and count("unknown-command", "blocked") == 1
                    and all(
                        statuses()[t] == "SUCCESS"
                        for t in ["publish", "bound", "unsafe"]
                    )
                ),
            )
            print("After restart:", statuses(), steps())
            assert count("unsafe", "effect") == 2
            assert count("bound", "create") == 1 and count("bound", "reuse-fake-A") == 1
            assert (
                count("unknown-create", "create") == 1
                and count("unknown-command", "effect") == 1
            )
            assert count("publish", "run") == 1 and count("publish", "release") == 2
            assert count("cancel", "run") == 1 and statuses()["cancel"] == "CANCELLED"
            print(
                "Event counts:",
                [
                    (r["task"], r["action"], r["n"])
                    for r in db.execute(
                        "SELECT task,action,count(*) n FROM probe GROUP BY 1,2 ORDER BY 1,2"
                    ).fetchall()
                ],
            )
            print(
                "Recovery attempts:",
                [
                    (r["workflow_uuid"], r["recovery_attempts"])
                    for r in db.execute(
                        "SELECT workflow_uuid,recovery_attempts FROM dbos.workflow_status WHERE workflow_uuid=ANY(%s) ORDER BY 1",
                        (list(CASES),),
                    ).fetchall()
                ],
            )
            rev = db.execute("SELECT revision FROM task WHERE id='publish'").fetchone()[
                "revision"
            ]
            print("Replayed publish revision:", rev, flush=True)
            assert rev == 2
            proc.kill()
            proc.wait(timeout=8)
            proc = start("old", "shared-executor")
            wait(proc, lambda: count("overlap", "first-held") == 1)
            other = start("new", "shared-executor")

            def succeeded():
                return (
                    db.execute(
                        "SELECT status FROM dbos.workflow_status WHERE workflow_uuid='overlap'"
                    ).fetchone()["status"]
                    == "SUCCESS"
                )

            wait(other, succeeded, 20)
            print(
                "Overlap entries:",
                db.execute(
                    "SELECT stage,action FROM probe WHERE task='overlap'"
                ).fetchall(),
            )
            assert proc.poll() is None
            (root / "allow-old").touch()
            wait(proc, lambda: count("overlap", "late-external-effect") == 1)
            assert (
                count("overlap", "run") == 2
                and count("overlap", "new-external-effect") == 1
                and succeeded()
            )
            print(
                "Overlap: two entries, first invocation still produced a simulated external effect after the second committed SUCCESS"
            )
        except BaseException:
            for file in sorted(root.glob("*.log")):
                print(
                    file.name,
                    file.read_text(errors="replace").replace(password, "[redacted]")[
                        -1460:
                    ],
                )
            raise
        finally:
            for child in (proc, other):
                if child and child.poll() is None:
                    child.kill()
                    child.wait(timeout=8)
            db.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(run_worker())
    else:
        main()
