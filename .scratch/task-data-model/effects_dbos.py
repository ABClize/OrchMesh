"""DBOS 3.9.0 crash windows, using only disposable PostgreSQL and two workers.

Run from the repository root with
apps/server/.venv/bin/python -B .scratch/task-data-model/effects_dbos.py
"""

import asyncio
import os
import signal
import subprocess
import sys
import tempfile
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from typing import Any

from dbos import DBOS, AsyncSQLAlchemyDatasource, DBOSConfig, SetWorkflowID, error
from psycopg import Cursor
from psycopg.rows import TupleRow, tuple_row
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

DIRECT = ("rollback", "direct", "tx-retry")
NESTED = ("nested", "receipt")
RETRIES = ("memory", "durable", "by-step", "by-key")
INTENTS = ("before", "after")
CASES = (*DIRECT, *NESTED, *RETRIES, *INTENTS, "ordinary", "saved", "error")
stopped = {case: asyncio.Event() for case in CASES}
sent = asyncio.Event()
interrupted = asyncio.Event()
ds: AsyncSQLAlchemyDatasource


async def barrier(case: str) -> None:
    """Signal the harness without returning to the caller in the first process."""
    if os.environ["STAGE"] == "seed":
        stopped[case].set()
        await asyncio.Event().wait()


class ProbeSession(AsyncSession):
    """Pause after the datasource COMMIT but before DBOS gets the return value."""

    async def __aexit__(self, type_: Any, value: Any, traceback: Any) -> None:
        await super().__aexit__(type_, value, traceback)
        if type_ is None and (case := self.info.get("barrier")):
            await barrier(case)


async def provider(case: str, payload: str) -> str:
    """An independent transaction stands in for a server accepting a request."""
    status = DBOS.step_status
    assert status and status.step_id == DBOS.step_id
    key = None
    if case == "by-step":
        key = f"{DBOS.workflow_id}/{DBOS.step_id}"
    if case == "by-key":
        key = "order-42"
    params = {
        "name": case,
        "payload": payload,
        "step": DBOS.step_id,
        "attempt": status.current_attempt,
        "key": key,
    }
    async with ds.engine.begin() as conn:
        await conn.execute(
            text("insert into calls(name,step,attempt) values (:name,:step,:attempt)"),
            params,
        )
        result = await conn.scalar(
            text(
                "insert into effects(name,payload,once_key) "
                "values (:name,:payload,:key) on conflict(once_key) do nothing "
                "returning payload"
            ),
            params,
        )
        if result is None:
            result = await conn.scalar(
                text("select payload from effects where once_key=:key"), params
            )
            assert result == payload
        return result


async def local(case: str) -> str:
    session = ds.sql_session()
    args = {"name": case}
    if case == "receipt":
        saved = await session.scalar(
            text("select result from receipt where name=:name"), args
        )
        if saved is not None:
            return saved
    result = await session.scalar(
        text(
            "insert into effects(name,payload) values (:name, 'write') "
            "returning id::text"
        ),
        args,
    )
    assert isinstance(result, str)
    if case == "receipt":
        await session.execute(
            text("insert into receipt values (:name,:result)"),
            {**args, "result": result},
        )
    if case == "tx-retry":
        # Deliberate anti-pattern. Only the local insert rolls back on 40001.
        await provider("escaped", "sent")
        if (
            await session.scalar(
                text("select count(*) from effects where name='escaped'")
            )
            == 1
        ):
            await session.execute(text("do $$ begin raise sqlstate '40001'; end $$"))
    if case == "rollback":
        await barrier(case)
    else:
        session.info["barrier"] = case
    return result


@DBOS.step(retries_allowed=False, preemptible=True)
async def wrapped(case: str) -> str:
    return await write(case)


@DBOS.step(retries_allowed=False)
async def with_intent(case: str) -> str:
    async with ds.engine.begin() as conn:
        row = await conn.scalar(
            text(
                "insert into receipt(name) values (:name) "
                "on conflict do nothing returning name"
            ),
            {"name": case},
        )
        if row is None:
            prior = await conn.scalar(
                text("select result from receipt where name=:name"), {"name": case}
            )
            return prior or "unknown"
    if case == "before":
        await barrier(case)
    result = await provider(case, "sent")
    await barrier(case)
    async with ds.engine.begin() as conn:
        await conn.execute(
            text("update receipt set result=:result where name=:name"),
            {"name": case, "result": result},
        )
    return result


async def unreliable(case: str) -> str:
    status = DBOS.step_status
    assert status and status.max_attempts == 2
    result = await provider(case, "sent")
    if status.current_attempt == 0:
        raise TimeoutError("first response lost")
    await barrier(case)
    return result


@DBOS.step(retries_allowed=False)
async def send(case: str, payload: str) -> str:
    result = await provider(case, payload)
    if case == "ordinary":
        await barrier(case)
    if case == "error":
        raise ValueError("response lost")
    return result


@DBOS.step(preemptible=True, retries_allowed=False)
async def interruptible() -> str:
    result = await provider("cancel", "sent")
    if not sent.is_set():
        sent.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            interrupted.set()
            raise
    return result


@DBOS.workflow()
async def cancellable() -> str:
    return await interruptible()


async def cancel_and_resume() -> None:
    with SetWorkflowID("cancel"):
        handle = await DBOS.start_workflow_async(cancellable)
    async with asyncio.timeout(15):
        await sent.wait()
        await DBOS.cancel_workflow_async("cancel")
        await interrupted.wait()
        try:
            await handle.get_result()
        except error.DBOSAwaitedWorkflowCancelledError:
            pass
        else:
            raise AssertionError("Cancelled workflow returned normally")
        assert await DBOS.list_workflow_steps_async("cancel") == []
        async with ds.engine.connect() as conn:
            query = text("select count(*) from effects where name='cancel'")
            assert await conn.scalar(query) == 1
        await DBOS.resume_workflow_async("cancel")
        assert await DBOS.get_result_async("cancel") == "sent"
        async with ds.engine.connect() as conn:
            assert await conn.scalar(query) == 2
    print("PASS preempted step: cancelled 1 effect with no record, resumed 2")


@DBOS.workflow()
async def probe(case: str) -> str:
    if case in DIRECT:
        return await write(case)
    if case in NESTED:
        return await wrapped(case)
    if case in INTENTS:
        return await with_intent(case)
    if case in RETRIES:
        return await DBOS.run_step_async(
            {
                "retries_allowed": True,
                "max_attempts": 2,
                "interval_seconds": 0.01,
                "durable_retries": case != "memory",
            },
            unreliable,
            case,
        )
    # Deliberate determinism violation: same step name and position, new input.
    payload = "B" if case == "saved" and os.environ["STAGE"] == "recover" else "A"
    try:
        result = await send(case, payload)
    except ValueError as exc:
        assert case == "error" and str(exc) == "response lost"
        result = "caught"
    await barrier(case)
    return result


async def recover() -> None:
    async with asyncio.timeout(45):
        results = {key: await DBOS.get_result_async(key) for key in CASES}
    assert all(results[key] == "unknown" for key in INTENTS)
    assert all(results[key] == "sent" for key in RETRIES)
    assert results["saved"] == results["ordinary"] == "A"
    assert results["error"] == "caught"
    async with ds.engine.connect() as conn:
        for case in DIRECT + NESTED:
            rows = await conn.scalars(
                text("select id from effects where name=:name order by id"),
                {"name": case},
            )
            ids = list(rows)
            assert len(ids) == (2 if case == "nested" else 1), (case, ids)
            assert str(ids[-1]) == results[case], (case, ids, results[case])
        assert (
            await conn.scalar(text("select count(*) from dbos.datasource_outputs")) == 0
        )
    print(
        "PASS automatic recovery, datasource rows cleared, saved A despite B, "
        "caught error replayed",
        flush=True,
    )
    # Deliberate operator action after success. It removes the replay protection.
    for name in ("direct", "receipt"):
        handle = await DBOS.rewind_workflow_async(name, start_step=1)
        result = await asyncio.wait_for(handle.get_result(), 20)
        assert (result == results[name]) == (name == "receipt")
    await cancel_and_resume()


async def worker() -> None:
    global ds, write
    url = os.environ["PROBE_URL"]
    config: DBOSConfig = {
        "name": "effects-probe",
        "system_database_url": url,
        "application_version": "fixed",
        "executor_id": "same-worker",
        "log_level": "ERROR",
        "enable_otlp": False,
    }
    ds = await AsyncSQLAlchemyDatasource.create(
        url,
        sessionmaker=async_sessionmaker(class_=ProbeSession, expire_on_commit=False),
    )
    write = ds.transaction(isolation_level="READ COMMITTED")(local)
    DBOS(config=config)
    DBOS.launch()
    try:
        if os.environ["STAGE"] == "seed":
            for case in CASES:
                with SetWorkflowID(case):
                    await DBOS.start_workflow_async(probe, case)
            async with asyncio.timeout(30):
                for case in CASES:
                    await stopped[case].wait()
            print("PASS all workflows at crash barriers", flush=True)
            os.kill(os.getpid(), signal.SIGKILL)
        else:
            await recover()
    finally:
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        await ds.engine.dispose()


def inspect_database(cursor: Cursor[TupleRow], offline: bool) -> None:
    cursor.execute("select name from effects")
    counts = Counter(name for (name,) in cursor.fetchall())
    cursor.execute("select name,step,attempt from calls order by id")
    calls = cursor.fetchall()
    cursor.execute("select workflow_id,step_id from dbos.datasource_outputs")
    checkpoints = set(cursor.fetchall())
    cursor.execute("select name from receipt where result is null")
    assert set(cursor.fetchall()) == {("before",), ("after",)}
    assert counts["before"] == 0 and counts["after"] == 1
    assert counts["escaped"] == 2 and counts["tx-retry"] == 1
    assert counts["saved"] == counts["error"] == counts["receipt"] == 1
    if offline:
        assert checkpoints == {("direct", 1), ("tx-retry", 1)}
        assert counts["rollback"] == 0
        assert counts["direct"] == counts["nested"] == counts["ordinary"] == 1
        cursor.execute(
            "select workflow_uuid,function_id,error is not null "
            "from dbos.operation_outputs"
        )
        assert set(cursor.fetchall()) == {
            ("saved", 1, False),
            ("error", 1, True),
            *((key, index, index == 1) for key in RETRIES[1:] for index in (1, 2)),
        }
        cursor.execute(
            "select count(*) from dbos.workflow_status where status='PENDING'"
        )
        assert cursor.fetchone() == (len(CASES),)
        print(
            "PASS offline: direct and tx-retry have datasource records only, "
            "nested and ordinary have none, rollback invisible"
        )
    else:
        assert not checkpoints and counts["rollback"] == 1
        assert counts["direct"] == counts["nested"] == counts["ordinary"] == 2
        print(
            "PASS after rewind: direct 2, receipt 1. Nested 2, ordinary 2. "
            "Sent before review 0/1. SQLSTATE 40001 local 1, escaped 2."
        )
    for key in RETRIES:
        durable = key != "memory"
        expected = [(1, 0), (3 if durable else 1, 1)]
        if not offline:
            expected += expected[-1:] if durable else expected.copy()
        visits = [(s, a) for name, s, a in calls if name == key]
        assert visits == expected, (key, visits)
        n = {"by-step": 2, "by-key": 1}.get(key, len(expected))
        assert counts[key] == n
        print(f"PASS {key} (step, attempt)={visits}, effects={n}")


def main() -> None:
    if not __debug__ or version("dbos") != "3.9.0":
        raise RuntimeError("Requires DBOS 3.9.0 and Python assertions")
    script = Path(__file__).resolve()
    sys.path.insert(0, str(script.parents[2] / "scripts/acceptance"))
    from postgres import connect, database

    with database() as (pg, password), tempfile.TemporaryDirectory() as cwd:
        url, conn = connect(pg, password)
        with conn, conn.cursor(row_factory=tuple_row) as cursor:
            print("PostgreSQL", conn.info.server_version, "DBOS", version("dbos"))
            cursor.execute(
                "create table effects(id bigserial primary key, name text, "
                "payload text, once_key text unique); "
                "create table calls(id bigserial primary key, name text, "
                "step int, attempt int); "
                "create table receipt(name text primary key, result text)"
            )
            for stage, code in (("seed", -signal.SIGKILL), ("recover", 0)):
                proc = subprocess.run(
                    [sys.executable, "-B", str(script), "worker"],
                    check=False,
                    cwd=cwd,
                    env={
                        "PATH": os.environ["PATH"],
                        "HOME": cwd,
                        "PROBE_URL": url,
                        "STAGE": stage,
                    },
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=100,
                )
                print(proc.stdout.replace(password, "***").strip())
                assert proc.returncode == code, (stage, proc.returncode)
                inspect_database(cursor, offline=stage == "seed")


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    else:
        main()
