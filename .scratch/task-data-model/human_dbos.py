"""Probe DBOS 3.9.0 with an isolated PostgreSQL and two real worker processes.

Run at repo root:
apps/server/.venv/bin/python .scratch/task-data-model/human_dbos.py
No app configuration, model, existing DB or Enterprise extension is required.
"""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

from dbos import (
    DBOS,
    AsyncSQLAlchemyDatasource,
    DBOSClient,
    DBOSConfig,
    SendMessage,
    SetWorkflowID,
    error,
)
from psycopg import Cursor
from psycopg.errors import UniqueViolation
from psycopg.rows import TupleRow, tuple_row
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

APP = "human-probe"
SHORT = 2
QUEUE = "single-slot"
committed = asyncio.Event()
entered = asyncio.Event()
release = asyncio.Event()
finished = asyncio.Event()


@DBOS.workflow()
async def receive(topic: str, seconds: float = 60):
    return await DBOS.recv_async(topic, timeout_seconds=seconds)


@DBOS.workflow()
async def suspended():
    try:
        await DBOS.recv_async("decision", timeout_seconds=1, suspend=True)
    except error.DBOSException as exc:
        return str(exc)


@DBOS.workflow()
async def mailbox():
    await DBOS.recv_async("gate")
    return [
        await DBOS.recv_async(topic, timeout_seconds=0)
        for topic in ["p1", "p2", "p1", "unkeyed", "unkeyed", "unkeyed"]
    ]


@DBOS.workflow()
async def latest_event():
    await DBOS.set_event_async("form", "A")
    await DBOS.set_event_async("form", "B")


def mark_visit():
    with Path("calls").open("a") as f:
        f.write("step\n")


@DBOS.step()
async def visit():
    await asyncio.to_thread(mark_visit)


@DBOS.step()
async def slow_step():
    entered.set()
    await release.wait()
    finished.set()


@DBOS.workflow()
async def in_flight():
    await slow_step()


@DBOS.workflow()
async def two_calls():
    await visit()
    a = await DBOS.recv_async("p1")
    b = await DBOS.recv_async("p2")
    return [a, b]


@DBOS.workflow()
async def same_pause():
    # Force one wake to be consumed before the second signal is sent.
    first = await DBOS.recv_async("pause/p")
    await DBOS.recv_async("gate")
    second = await DBOS.recv_async("pause/p", timeout_seconds=0)
    return [first, second]


async def read_deadline():
    # As in advance(), return a relative timeout from a checkpointed transaction.
    at = await datasource.sql_session().scalar(text("select clock_timestamp()"))
    return at.timestamp() + SHORT, SHORT


@DBOS.workflow()
async def before_timer():
    deadline, seconds = await remaining()
    # Test-only fault injection in the gap between two durable operations.
    if os.environ["STAGE"] == "seed":
        committed.set()
        await asyncio.Event().wait()
    value = await DBOS.recv_async("gap", timeout_seconds=seconds)
    return deadline, value


async def start(key, func, *args, queued=False):
    with SetWorkflowID(key):
        if queued:
            return await DBOS.enqueue_workflow_async(QUEUE, func, *args)
        return await DBOS.start_workflow_async(func, *args)


async def status(key: str) -> str:
    current = await DBOS.get_workflow_status_async(key)
    assert current is not None, f"Missing workflow {key}"
    return current.status


async def result(key):
    return await asyncio.wait_for(DBOS.get_result_async(key), 20)


async def checkpoint(key, name="DBOS.sleep", count=1):
    async with asyncio.timeout(12):
        while True:
            rows = await DBOS.list_workflow_steps_async(key)
            matches = [r for r in rows if r["function_name"] == name]
            if len(matches) >= count:
                return matches[-1]
            await asyncio.sleep(0.03)


async def atomicity(client, url):
    engine = create_async_engine(url.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "create table answer (id int unique deferrable initially deferred)"
                )
            )
        await start("commit", receive, "p1")
        await checkpoint("commit")

        async def counts():
            async with engine.connect() as other:
                return tuple(
                    (
                        await other.execute(
                            text(
                                "select (select count(*) from answer), "
                                "(select count(*) from dbos.notifications "
                                "where destination_uuid='commit')"
                            )
                        )
                    ).one()
                )

        async def write(messages, fail=False):
            async with engine.begin() as conn:
                await conn.execute(text("insert into answer values (1)"))
                if fail:
                    await conn.execute(text("insert into answer values (1)"))
                await conn.run_sync(
                    lambda c: client.send_bulk_in_transaction(c, messages)
                )
                assert await counts() == (0, 0)

        msg = SendMessage("commit", "p1", "p1", "answer/q1")
        try:
            await write([msg], fail=True)
        except IntegrityError as exc:
            assert isinstance(exc.orig, UniqueViolation)
            assert exc.orig.sqlstate == "23505"
        else:
            raise AssertionError("Expected deferred unique constraint violation")
        assert await counts() == (0, 0)
        try:
            await write([msg, SendMessage("missing", "hi")])
        except error.DBOSNonExistentWorkflowError:
            pass
        else:
            raise AssertionError("Missing destination was accepted")
        assert await counts() == (0, 0)
        assert await status("commit") == "PENDING"
        await write([msg])
        assert await result("commit") == "p1"
        assert await counts() == (1, 1)
        print(
            "PASS same transaction: before commit 0/0, rejected 0/0, "
            "bad target 0/0, committed 1/1"
        )
    finally:
        await engine.dispose()


async def messages(client):
    await start("mail", mailbox)
    await start("other", receive, "p2")
    await client.send_async("mail", "A", "p1", idempotency_key="same")
    await client.send_async("mail", "changed", "p1", idempotency_key="same")
    await client.send_async("mail", "B", "p2", idempotency_key="same")
    await client.send_async("other", "B", "p2", idempotency_key="same")
    assert await result("other") == "B"
    try:
        await client.send_bulk_async(
            [SendMessage(dest, 1, "p1", "duplicate") for dest in ["mail", "other"]]
        )
    except error.DBOSException as exc:
        assert "duplicate idempotency keys" in str(exc)
    else:
        raise AssertionError("Expected duplicate keys in batch to be rejected")
    for _ in range(2):
        await client.send_async("mail", "C", "unkeyed")
    await client.send_async("mail", True, "gate")
    assert await result("mail") == ["A", None, None, "C", "C", None]
    await client.send_async("mail", "after success", "p3")
    assert await status("mail") == "SUCCESS"
    await start("events", latest_event)
    await result("events")
    for _ in range(2):
        assert await client.get_event_async("events", "form") == "B"
    print(
        "PASS keyed per destination across topics, changed payload ignored, "
        "unkeyed twice, event B/B"
    )


async def capacity(client):
    await start("suspend", suspended)
    reason = await result("suspend")
    assert isinstance(reason, str) and "Transact Enterprise" in reason
    await DBOS.register_queue_async(
        QUEUE, global_concurrency=1, polling_interval_sec=0.1
    )
    await start("q1", receive, "go", queued=True)
    await checkpoint("q1")
    await start("q2", receive, "go", queued=True)
    await client.send_async("q2", "prefilled", "go")
    await asyncio.sleep(0.6)
    assert await status("q1") == "PENDING" and await status("q2") == "ENQUEUED"
    await client.send_async("q1", "release", "go")
    assert await result("q1") == "release"
    assert await result("q2") == "prefilled"
    print("PASS suspend requires Enterprise, single-slot queue PENDING + ENQUEUED")


async def partial_wake(client):
    for key, second_key in (("per-pause", "p"), ("per-call", "p/q2")):
        await start(key, same_pause)
        await client.send_async(
            key, "q1", "pause/p", idempotency_key="p" if key == "per-pause" else "p/q1"
        )
        await checkpoint(key, count=2)
        await client.send_async(key, "q2", "pause/p", idempotency_key=second_key)
        await client.send_async(key, True, "gate")
        assert await result(key) == ["q1", None if key == "per-pause" else "q2"]
    print("PASS keyed by pause loses second wake, keyed by call preserves it")


async def seed(client):
    handle = await start("in-flight", in_flight)
    await asyncio.wait_for(entered.wait(), 5)
    await DBOS.cancel_workflow_async("in-flight")
    assert await status("in-flight") == "CANCELLED" and not finished.is_set()
    release.set()
    await asyncio.wait_for(finished.wait(), 5)
    try:
        await asyncio.wait_for(handle.get_result(), 5)
    except error.DBOSAwaitedWorkflowCancelledError:
        pass
    else:
        raise AssertionError("Cancelled step appears to have returned normally")
    print("PASS ordinary step still ran after workflow cancellation")
    await start("cancel", receive, "decision")
    await checkpoint("cancel")
    await DBOS.cancel_workflow_async("cancel")
    assert await status("cancel") == "CANCELLED"
    await start("replay", two_calls)
    await client.send_async("replay", "first", "p1", idempotency_key="p1/q")
    await checkpoint("replay", count=2)
    await start("gap", before_timer)
    await asyncio.wait_for(committed.wait(), 5)
    for key in ("empty", "late"):
        await start(key, receive, "decision", SHORT)
        await checkpoint(key)
        assert await status(key) == "PENDING"
    print(
        "PASS seed: first answer consumed, second waiting, timers recorded, crash",
        flush=True,
    )
    os._exit(77)


async def recover(client):
    assert await result("replay") == ["first", "second"]
    assert Path("calls").read_text() == "step\n"
    assert await result("empty") is None
    assert await result("late") == "after timeout"
    assert await status("cancel") == "CANCELLED"
    await DBOS.resume_workflow_async("cancel")
    assert await result("cancel") == "after cancellation"
    gap = await result("gap")
    assert isinstance(gap, (tuple, list)) and len(gap) == 2
    deadline, value = gap
    timer = await checkpoint("gap")
    ends_at = timer["output"]
    assert isinstance(ends_at, float) and isinstance(deadline, float)
    assert value is None and ends_at > deadline + SHORT
    print(
        "PASS replay: one visit, offline second delivered, "
        "timer empty=None, late=after timeout"
    )
    print(
        "PASS cancelled stays CANCELLED until explicit resume, "
        "then consumes queued message"
    )
    print(
        f"PASS before recv: new timer ends {ends_at - deadline:.2f}s "
        "after business deadline"
    )


async def worker():
    global datasource, remaining
    url = os.environ["PROBE_URL"]
    config: DBOSConfig = {
        "name": APP,
        "system_database_url": url,
        "application_version": "fixed",
        "executor_id": "same-worker",
        "log_level": "ERROR",
        "enable_otlp": False,
    }
    datasource = await AsyncSQLAlchemyDatasource.create(url)
    remaining = datasource.transaction(isolation_level="READ COMMITTED")(read_deadline)
    DBOS(config=config)
    DBOS.launch()
    client = DBOSClient(system_database_url=url, application_name=APP)
    try:
        if os.environ["STAGE"] == "seed":
            await atomicity(client, url)
            await messages(client)
            await capacity(client)
            await partial_wake(client)
            await seed(client)
        else:
            await recover(client)
    finally:
        client.destroy()
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        await datasource.engine.dispose()


def checkpoints(cursor: Cursor[TupleRow]) -> int:
    cursor.execute(
        "select count(*) from dbos.datasource_outputs where workflow_id='gap'"
    )
    row = cursor.fetchone()
    assert row is not None and isinstance(row[0], int)
    return row[0]


def offline(url: str, cursor: Cursor[TupleRow]) -> None:
    time.sleep(SHORT + 0.5)
    assert checkpoints(cursor) == 1
    client = DBOSClient(system_database_url=url, application_name=APP)
    try:
        for key in ("late", "empty"):
            steps = client.list_workflow_steps(key)
            assert [r["function_name"] for r in steps] == ["DBOS.sleep"]
            ends_at = steps[0]["output"]
            assert isinstance(ends_at, float) and ends_at < time.time()
        client.send("replay", "ignored", "p1", idempotency_key="p1/q")
        client.send("replay", "stale", "p1", idempotency_key="p1/stale")
        client.send("replay", "second", "p2", idempotency_key="p2/q")
        client.send("cancel", "after cancellation", "decision")
        client.send("late", "after timeout", "decision")
        cursor.execute(
            "select count(*) from dbos.notifications where not consumed "
            "and destination_uuid in ('cancel','mail','late','replay')"
        )
        assert cursor.fetchone() == (5,)
    finally:
        client.destroy()


def main():
    if not __debug__ or version("dbos") != "3.9.0":
        raise RuntimeError("Requires dbos==3.9.0 and Python assertions")
    if os.environ.get("DBOS__CLOUD") == "true":
        raise RuntimeError("Local only")
    script = Path(__file__).resolve()
    sys.path.insert(0, str(script.parents[2] / "scripts/acceptance"))
    from postgres import connect, database

    with database() as (pg, password), tempfile.TemporaryDirectory() as cwd:
        url, conn = connect(pg, password)
        with conn, conn.cursor(row_factory=tuple_row) as cursor:
            print("PostgreSQL", conn.info.server_version, "DBOS", version("dbos"))
            for stage, code in (("seed", 77), ("recover", 0)):
                proc = subprocess.run(
                    [sys.executable, str(script), "worker"],
                    cwd=cwd,
                    check=False,
                    env={
                        "PATH": os.environ["PATH"],
                        "HOME": cwd,
                        "PROBE_URL": url,
                        "STAGE": stage,
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=75,
                )
                print(proc.stdout.replace(password, "***").strip())
                assert proc.returncode == code, (stage, proc.returncode)
                if stage == "seed":
                    offline(url, cursor)
            cursor.execute(
                "select topic, consumed from dbos.notifications "
                "where destination_uuid='replay' order by topic, consumed desc"
            )
            assert cursor.fetchall() == [
                ("p1", True),
                ("p1", False),
                ("p2", True),
            ]
            print("PASS p1 duplicate suppressed, stale p1 unconsumed, p2 consumed")
            assert checkpoints(cursor) == 0
            print("PASS datasource checkpoint 1 while waiting, 0 after completion")


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    else:
        main()
