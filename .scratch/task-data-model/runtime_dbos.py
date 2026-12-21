"""Test DBOS startup, cancellation and recovery with no OrchMesh state.

Run from the repo root with
apps/server/.venv/bin/python -B .scratch/task-data-model/runtime_dbos.py
"""

import asyncio
import os
import signal
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

from dbos import DBOS, AsyncSQLAlchemyDatasource, DBOSClient, DBOSConfig, SetWorkflowID
from psycopg import Cursor
from psycopg.rows import TupleRow, tuple_row
from pydantic_ai import Agent
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from sqlalchemy import text

APP = "runtime-probe"
QUEUE = "tasks"
CANCEL = ("direct", "wrapped", "split")
STAGES = {
    "seed": ("worker-a", "v1"),
    "split": ("worker-b", "v1"),
    "different-executor": ("worker-b", "v1"),
    "different-version": ("worker-a", "v2"),
    "recover": ("worker-a", "v1"),
}


class Worker:
    """Only this process has its event loop, events and database engine."""

    def __init__(self, stage: str, ds: AsyncSQLAlchemyDatasource):
        self.stage = stage
        self.ds = ds
        self.loop = asyncio.get_running_loop()
        self.active: dict[str, asyncio.Event] = {}
        self.started = {k: asyncio.Event() for k in (*CANCEL, "pending", "replay")}
        self.interrupted = {k: asyncio.Event() for k in CANCEL}
        self.waiting = {k: asyncio.Event() for k in CANCEL}
        self.allow_exit = {k: asyncio.Event() for k in CANCEL}
        self.reads: set[str] = set()
        self.slot = asyncio.Semaphore(0)
        self.queued = asyncio.Event()
        self.left = asyncio.Event()

    async def model(self, messages: list[ModelMessage], _: AgentInfo) -> ModelResponse:
        req = messages[-1]
        assert isinstance(req, ModelRequest)
        part = req.parts[-1]
        assert isinstance(part, UserPromptPart) and isinstance(part.content, str)
        tid = part.content
        assert self.loop is asyncio.get_running_loop()
        async with self.ds.engine.begin() as conn:
            await conn.execute(
                text("insert into calls values (:tid, :stage)"),
                {"tid": tid, "stage": self.stage},
            )
        if tid in CANCEL or (tid == "pending" and self.stage == "seed"):
            self.started[tid].set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                if tid in CANCEL:
                    self.interrupted[tid].set()
                    # Cancellation has reached a real Pydantic AI model step.
                    # Hold its cleanup open while another workflow tries to seal.
                    await self.allow_exit[tid].wait()
                raise
        return ModelResponse(parts=[TextPart(f"{tid}/{self.stage}")])

    async def bound(self, tid: str) -> str:
        return tid


def register(app: Worker):
    # A normal bound method is read-only for the metadata DBOS attaches.
    try:
        DBOS.workflow(name="bound")(app.bound)
    except AttributeError as exc:
        assert "__orig_func" in str(exc)
    else:
        raise AssertionError("Expected a bound method to reject workflow metadata")

    ds = app.ds
    runtime = Agent(
        FunctionModel(app.model),
        name="probe_agent",
        capabilities=[
            DBOSDurability(
                parallel_execution_mode="sequential",
                model_step_config={"preemptible": True},
            )
        ],
    )

    @ds.transaction(name="begin", isolation_level="READ COMMITTED")
    async def begin(tid: str) -> str:
        await ds.sql_session().execute(
            text("insert into claims values (:tid, :stage)"),
            {"tid": tid, "stage": app.stage},
        )
        return app.stage

    @ds.transaction(name="publish", isolation_level="READ COMMITTED")
    async def publish(tid: str, output: str) -> str:
        await ds.sql_session().execute(
            text("insert into published values (:tid, :stage, :result)"),
            {"tid": tid, "stage": app.stage, "result": output},
        )
        if tid == "replay" and app.stage == "seed":
            app.started[tid].set()
            await asyncio.Event().wait()  # Deliberately crash before COMMIT.
        return app.stage

    @DBOS.step(name="read_turn")
    async def read(tid: str) -> str:
        app.reads.add(tid)
        return tid

    @DBOS.workflow(name="run_agent_turn")
    async def run_turn(tid: str) -> str:
        if tid == "queued":
            app.queued.set()
            await app.slot.acquire()
        assert tid not in app.active
        app.active[tid] = asyncio.Event()
        try:
            return (await runtime.run(await read(tid))).output
        finally:
            app.active.pop(tid).set()
            if tid == "queued":
                app.left.set()

    @DBOS.step(name="cancel_workers")
    async def wrapped(tids: list[str]) -> None:
        await DBOS.cancel_workflows_async(tids, cancel_children=True)

    @DBOS.step(name="seal_once")
    async def seal(tid: str) -> None:
        if done := app.active.get(tid):
            app.waiting[tid].set()
            await done.wait()
        assert tid not in app.active
        # This marks where a provider check would start. No actual VM here.
        async with ds.engine.begin() as conn:
            await conn.execute(
                text("insert into seals values (:tid, :stage)"),
                {"tid": tid, "stage": app.stage},
            )

    @DBOS.workflow(name="close_tasks")
    async def close(tids: list[str]) -> None:
        if tids == ["wrapped"]:
            await wrapped(tids)
        else:
            await DBOS.cancel_workflows_async(tids, cancel_children=True)
        for tid in tids:
            await seal(tid)
            await publish(tid, "cancelled")

    @DBOS.workflow(name="execute_task")
    async def execute(tid: str) -> tuple[str, str, str]:
        original = await begin(tid)
        result = await run_turn(tid)
        return original, result, await publish(tid, result)

    @DBOS.workflow(name="bad_parent")
    async def parent() -> str:
        try:
            await close(["bad"])
        except ValueError as exc:
            assert "cannot cancel itself" in str(exc) and "ancestor" in str(exc)
            return "refused"
        raise AssertionError("A child was allowed to cancel its own ancestor")

    return close


async def status(tid: str) -> str:
    found = await DBOS.get_workflow_status_async(tid)
    assert found
    return found.status


async def worker(stage: str, url: str) -> None:
    executor, revision = STAGES[stage]
    config: DBOSConfig = {
        "name": APP,
        "system_database_url": url,
        "application_version": revision,
        "executor_id": executor,
        "enable_otlp": False,
        "log_level": "ERROR",
    }
    ds = await AsyncSQLAlchemyDatasource.create(url)
    app = Worker(stage, ds)
    DBOS(config=config)
    close = register(app)
    DBOS.launch()
    client = DBOSClient(system_database_url=url, application_name=APP)

    async def enqueue(tid: str, name: str = "execute_task", *args: object) -> None:
        async with ds.engine.begin() as conn:
            await conn.run_sync(
                lambda sync: client.enqueue_in_transaction(
                    sync,
                    {
                        "queue_name": QUEUE,
                        "workflow_id": tid,
                        "workflow_name": name,
                        "app_version": revision,
                    },
                    *args,
                )
            )

    try:
        await DBOS.register_queue_async(QUEUE, polling_interval_sec=0.1)
        if stage == "seed":
            await enqueue("bad", "bad_parent")
            assert await DBOS.get_result_async("bad") == "refused"
            for tid in app.started:
                await enqueue(tid, "execute_task", tid)
            for ready in app.started.values():
                await ready.wait()
            for tid in ("wrapped", "direct"):
                await enqueue("close/" + tid, "close_tasks", [tid])
                await app.waiting[tid].wait()
                await app.interrupted[tid].wait()
                assert tid in app.active and await status(tid) == "CANCELLED"
                assert await status("close/" + tid) == "PENDING"
            async with ds.engine.connect() as conn:
                assert await conn.scalar(text("select count(*) from seals")) == 0
            app.allow_exit["wrapped"].set()
            await DBOS.get_result_async("close/wrapped")
            assert "wrapped" not in app.active
            await enqueue("queued", "execute_task", "queued")
            await app.queued.wait()
            assert "queued" not in app.active
            await enqueue("close/queued", "close_tasks", ["queued"])
            await DBOS.get_result_async("close/queued")
            app.slot.release()
            await app.left.wait()
            assert await status("queued") == "CANCELLED"
            assert "queued" not in app.reads
            print("PASS cancelled before slot acquisition", flush=True)
            print(
                "PASS ancestor refused, CANCELLED before cleanup, local gate",
                flush=True,
            )
            await asyncio.to_thread(run_process, "split", url, Path.cwd())
            await app.interrupted["split"].wait()
            assert "split" in app.active
            assert await status("close/split") == "SUCCESS"
            print("PASS worker B retired split while worker A was active", flush=True)
            os.kill(os.getpid(), signal.SIGKILL)
        elif stage == "split":
            # Deliberately violate the app's single-worker assumption.
            with SetWorkflowID("close/split"):
                handle = await DBOS.start_workflow_async(close, ["split"])
            await handle.get_result()
            assert not app.active
        elif stage in ("different-executor", "different-version"):
            await enqueue(stage, "execute_task", stage)
            assert await DBOS.get_result_async(stage) == (
                stage,
                stage + "/" + stage,
                stage,
            )
            for tid in ("replay", "pending", "close/direct"):
                assert await status(tid) == "PENDING"
            print(f"PASS {stage} ran new work but did not recover worker-a v1")
        else:
            assert await DBOS.get_result_async("replay") == (
                "seed",
                "replay/seed",
                "recover",
            )
            assert await DBOS.get_result_async("pending") == (
                "seed",
                "pending/recover",
                "recover",
            )
            await DBOS.get_result_async("close/direct")
            for tid in CANCEL:
                assert await status(tid) == "CANCELLED"
            print("PASS v1 rebound closures, recovered parent, child and control")
    finally:
        await asyncio.to_thread(DBOS.destroy, destroy_registry=True)
        client.destroy()
        await ds.engine.dispose()


def inspect(cursor: Cursor[TupleRow], final: bool) -> None:
    cursor.execute(
        "select parent_workflow_id, status from dbos.workflow_status "
        "where name='run_agent_turn' and parent_workflow_id in "
        "('direct','wrapped','split','queued') order by parent_workflow_id"
    )
    assert cursor.fetchall() == [(k, "CANCELLED") for k in sorted((*CANCEL, "queued"))]
    for tid in ("direct", "wrapped"):
        cursor.execute(
            "select o.function_name, w.xmin = o.xmin "
            "from dbos.workflow_status w join dbos.operation_outputs o "
            "on o.workflow_uuid = 'close/' || w.workflow_uuid "
            "where w.workflow_uuid=%s and o.function_id=1",
            (tid,),
        )
        expected = (
            ("DBOS.cancelWorkflow", True)
            if tid == "direct"
            else ("cancel_workers", False)
        )
        assert cursor.fetchall() == [expected]
        if not final:
            print(f"PASS {tid}: {expected[0]}, same transaction = {expected[1]}")
    cursor.execute("select * from seals")
    expected_seals = {("wrapped", "seed"), ("split", "split"), ("queued", "seed")}
    if final:
        expected_seals.add(("direct", "recover"))
    assert set(cursor.fetchall()) == expected_seals
    cursor.execute("select tid, stage from published where result='cancelled'")
    assert set(cursor.fetchall()) == expected_seals
    cursor.execute("select tid, stage from calls where tid in ('replay','pending')")
    expected_calls = [("pending", "seed"), ("replay", "seed")]
    if final:
        expected_calls.append(("pending", "recover"))
    assert sorted(cursor.fetchall()) == sorted(expected_calls)
    cursor.execute(
        "select o.function_name from dbos.operation_outputs o join "
        "dbos.workflow_status w on w.workflow_uuid = o.workflow_uuid "
        "where w.parent_workflow_id = 'queued'"
    )
    assert cursor.fetchall() == []
    if not final:
        cursor.execute(
            "select name, executor_id, application_version from dbos.workflow_status "
            "where status='PENDING' order by name"
        )
        assert cursor.fetchall() == [
            (name, "worker-a", "v1")
            for name in (
                "close_tasks",
                "execute_task",
                "execute_task",
                "run_agent_turn",
            )
        ]
        cursor.execute("select count(*) from published where tid='replay'")
        assert cursor.fetchone() == (0,)
    else:
        cursor.execute(
            "select count(*) from dbos.workflow_status where status='PENDING'"
        )
        assert cursor.fetchone() == (0,)
        cursor.execute(
            "select function_name from dbos.operation_outputs "
            "where workflow_uuid = 'close/direct' order by function_id"
        )
        assert [r[0] for r in cursor.fetchall()] == [
            "DBOS.cancelWorkflow",
            "seal_once",
            "publish",
        ]
        print("PASS completed model called once, interrupted model twice, no pending")


def run_process(stage: str, url: str, cwd: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), stage],
        cwd=cwd,
        env={"PATH": os.environ["PATH"], "HOME": str(cwd), "PROBE_URL": url},
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=75,
    )
    password = urlsplit(url).password
    assert password
    print(proc.stdout.replace(password, "***").strip(), flush=True)
    assert proc.returncode == (-signal.SIGKILL if stage == "seed" else 0)


def main() -> None:
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    assert version("dbos") == "3.9.0"
    assert version("pydantic-ai-slim") == "2.83.0"
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/acceptance"))
    from postgres import connect, database

    with database() as (pg, password), tempfile.TemporaryDirectory() as cwd:
        url, conn = connect(pg, password)
        with conn, conn.cursor(row_factory=tuple_row) as cursor:
            print("PostgreSQL", conn.info.server_version)
            for table in ("claims", "published", "seals", "calls"):
                pk = "" if table == "calls" else "primary key"
                result = ", result text" if table == "published" else ""
                cursor.execute(
                    f"create table {table}(tid text {pk}, stage text{result})"
                )
            for stage in ("seed", "different-version", "recover"):
                run_process(stage, url, Path(cwd))
                inspect(cursor, final=stage == "recover")


async def entrypoint() -> None:
    async with asyncio.timeout(50):
        if sys.argv[1] == "different-version":
            # Repeat a complete startup on the same process and loop.
            await worker("different-executor", os.environ["PROBE_URL"])
        await worker(sys.argv[1], os.environ["PROBE_URL"])


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    else:
        asyncio.run(entrypoint())
