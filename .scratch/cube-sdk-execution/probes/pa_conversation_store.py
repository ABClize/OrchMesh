"""Check Harness conversation writes and DBOS replay on disposable PostgreSQL only."""

import asyncio
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path

import asyncpg
import psycopg
from dbos import DBOS, AsyncSQLAlchemyDatasource, SetWorkflowID
from pydantic_ai import Agent, Conversation, DeferredToolRequests
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from pydantic_ai_harness.step_persistence import PostgresStepStore, StepPersistence
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database

OWNER = "tenant/owner"


def pair(label):
    return [
        ModelRequest(parts=[UserPromptPart(label)]),
        ModelResponse(parts=[TextPart("answer " + label)]),
    ]


async def history(dsn):
    async with asyncpg.create_pool(dsn, min_size=2, max_size=4) as pool:
        store = PostgresConversationStore(pool)
        seed = Conversation(conversation_id="source", messages=pair("first"))
        prefix = await store.save(seed, scope=OWNER)
        a, b = await asyncio.gather(
            *(store.load("source", scope=OWNER) for _ in range(2))
        )
        assert a.revision == b.revision
        a.messages.extend(pair("a"))
        b.messages.extend(pair("b"))
        outcomes = await asyncio.gather(
            store.save(a, scope=OWNER),
            store.save(b, scope=OWNER),
            return_exceptions=True,
        )
        assert sum(isinstance(r, ConversationConflict) for r in outcomes) == 1, outcomes
        assert sum(isinstance(r, list) and len(r) == 2 for r in outcomes) == 1
        assert (
            await pool.fetchval("select count(*) from step_persistence_conv_entries")
            == 4
        )
        assert await store.load("source", scope="another") is None
        assert await store.load("source") is not None
        try:
            await store.fork("source", scope="another")
        except UserError:
            pass
        else:
            raise AssertionError("owner mismatch")
        current = await store.load("source", scope=OWNER)
        call = ToolCallPart("pending", {}, tool_call_id="request")
        current.messages.extend(
            [ModelRequest(parts=[UserPromptPart("ask")]), ModelResponse(parts=[call])]
        )
        current.deferred_tool_requests = DeferredToolRequests(calls=[call])
        current.usage.requests = 3
        await store.save(current, scope=OWNER)
        whole = await store.fork("source", new_conversation_id="whole", scope=OWNER)
        assert (
            whole.deferred_tool_requests.calls[0].tool_call_id == "request"
            and whole.usage.requests == 3
        )
        fork = await store.fork(
            "source", new_conversation_id="fork", from_entry=prefix[-1].id, scope=OWNER
        )
        assert fork.deferred_tool_requests is None and fork.usage.requests == 0
        fork.messages.extend(pair("fork"))
        await store.save(fork, scope=OWNER)
        entries = await store.load_entries("fork", scope=OWNER)
        assert [e.id for e in entries[:2]] == [e.id for e in prefix]
        assert (
            len(entries) == 4
            and len((await store.load("source", scope=OWNER)).messages) == 6
        )
        assert (await store.load("source", scope=OWNER)).revision == current.revision
        assert (
            await pool.fetchval("select count(*) from step_persistence_conv_entries")
            == 8
        )
        print(
            "CAS 1 saved / 1 conflict, scope checked, source=6 fork=4 shared=2, pending at head only",
            flush=True,
        )


def trace(label):
    with psycopg.connect(os.environ["PROBE_URL"]) as conn:
        conn.execute("insert into calls values (%s, %s)", (os.environ["STAGE"], label))


def model(messages, info):
    trace("model")
    if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
        return ModelResponse(parts=[TextPart("done")])
    return ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="read")])


@DBOS.step()
async def protected_read() -> str:
    trace("protected")
    return "ok"


async def lookup() -> str:
    trace("lookup")
    return await protected_read()


async def missing_begin():
    # Negative control. A SQLAlchemy transaction may not yet have started on the driver.
    session = ds.sql_session()
    raw = await (await session.connection()).get_raw_connection()
    assert not raw.driver_connection.is_in_transaction()
    conv = Conversation(conversation_id="leak", messages=pair("x"))
    await PostgresConversationStore(connection=raw.driver_connection).save(
        conv, scope=OWNER
    )
    await session.execute(text("insert into published values ('leak','bad')"))
    raise RuntimeError("rollback")


async def publish(conv, fail=False):
    session = ds.sql_session()
    xid = await session.scalar(text("select txid_current()"))
    raw = await (await session.connection()).get_raw_connection()
    driver = raw.driver_connection
    assert (
        driver.is_in_transaction()
        and await driver.fetchval("select txid_current()") == xid
    )
    entries = await PostgresConversationStore(connection=driver).save(conv, scope=OWNER)
    head = entries[-1].id
    await session.execute(
        text("insert into published values (:cid,:head)"),
        {"cid": conv.conversation_id, "head": head},
    )
    if fail:
        raise RuntimeError("rollback")
    trace("publish")
    if os.environ["STAGE"] == "first":
        event.listen(
            session.sync_session, "after_commit", lambda _: os._exit(76), once=True
        )
    return head


@DBOS.workflow()
async def task():
    result = await agent.run(
        "run tool", conversation=Conversation(conversation_id="main")
    )
    assert result.output == "done"
    return await commit(result.conversation)


async def worker():
    global ds, commit, agent
    dsn = os.environ["PROBE_URL"]
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://"))
    ds = await AsyncSQLAlchemyDatasource.create(dsn, engine=engine)
    commit = ds.transaction(isolation_level="READ COMMITTED")(publish)
    async with asyncpg.create_pool(dsn, min_size=1, max_size=4) as pool:
        store = PostgresConversationStore(pool)
        steps = PostgresStepStore(pool)
        DBOS(
            config={
                "name": "conversation-trial",
                "application_version": "trial-v1",
                "system_database_url": dsn.replace(
                    "postgresql://", "postgresql+psycopg://"
                ),
                "enable_otlp": False,
            }
        )
        agent = Agent(
            FunctionModel(model),
            name="trial",
            tools=[lookup],
            capabilities=[
                DBOSDurability(),
                StepPersistence(store=steps, capture_frontier=True),
            ],
        )
        DBOS.launch()
        try:
            if os.environ["STAGE"] == "first":
                discarded = Conversation(conversation_id="discard", messages=pair("x"))
                try:
                    await commit(discarded, True)
                except RuntimeError as exc:
                    assert str(exc) == "rollback"
                else:
                    raise AssertionError("rollback not exercised")
                assert (
                    discarded.revision is not None
                    and await store.load("discard", scope=OWNER) is None
                )
                assert await pool.fetchval("select count(*) from published") == 0
                assert (
                    await pool.fetchval(
                        "select count(*) from step_persistence_conv_entries"
                    )
                    == 8
                )
                try:
                    await ds.transaction(isolation_level="READ COMMITTED")(
                        missing_begin
                    )()
                except RuntimeError as exc:
                    assert str(exc) == "rollback"
                else:
                    raise AssertionError("missing negative control")
                assert await store.load("leak", scope=OWNER) is not None
                assert await pool.fetchval("select count(*) from published") == 0
                with SetWorkflowID("job"):
                    handle = await DBOS.start_workflow_async(task)
                await handle.get_result()
                raise AssertionError("worker survived injected exit")
            head = await DBOS.get_result_async("job")
            assert head == await pool.fetchval(
                "select head from published where cid='main'"
            )
            entries = await store.load_entries("main", scope=OWNER)
            assert len(entries) == 4 and entries[-1].id == head
            [run] = await steps.list_runs(conversation_id="main")
            snaps = await steps.list_snapshots(
                run_id=run.run_id, include_interrupted=True
            )
            assert len(snaps[-1].messages) == 4
            assert (
                await steps.get_tool_effect(run_id=run.run_id, tool_call_id="read")
            ).status == "completed"
            print("snapshots", [(s.state, len(s.messages)) for s in snaps])
        finally:
            await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
            await engine.dispose()


def main():
    print(
        {
            k: version(k)
            for k in [
                "dbos",
                "pydantic-ai-slim",
                "pydantic-ai-harness",
                "sqlalchemy",
                "asyncpg",
            ]
        }
    )
    with (
        database() as (box, pwd),
        tempfile.TemporaryDirectory(prefix="pa-history-") as home,
    ):
        dsn, c = connect(box, pwd)
        with c:
            c.execute("create table published(cid text primary key, head text)")
            c.execute("create table calls(stage text, label text)")
            asyncio.run(history(dsn))
            for stage, expected in [("first", 76), ("restart", 0)]:
                p = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), "worker"],
                    cwd=home,
                    check=False,
                    env={
                        "HOME": home,
                        "PATH": os.environ["PATH"],
                        "STAGE": stage,
                        "PROBE_URL": dsn,
                        "DBOS__VMID": "trial-worker",
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
                if p.returncode != expected:
                    raise RuntimeError(
                        (p.stdout + p.stderr).replace(pwd, "***")[-3800:]
                    )
                print(p.stdout.strip())
                if stage == "first":
                    row = c.execute("""select d.step_id, w.status, o.function_id, p.head=r.head_id as match
                        from dbos.datasource_outputs d join dbos.workflow_status w on w.workflow_uuid=d.workflow_id
                        left join dbos.operation_outputs o on o.workflow_uuid=d.workflow_id and o.function_id=d.step_id
                        cross join published p join step_persistence_conv_records r on r.conversation_id=p.cid
                        where d.workflow_id='job' and d.error is null and p.cid='main'""").fetchone()
                    assert (
                        row
                        and row["match"]
                        and row["status"] == "PENDING"
                        and row["function_id"] is None
                    ), row
                    print("rollback OK, hard exit after commit", row)
            rows = [
                tuple(r.values())
                for r in c.execute("select stage,label from calls order by stage,label")
            ]
            print("after restart", rows)
            assert rows == [
                ("first", "lookup"),
                ("first", "model"),
                ("first", "model"),
                ("first", "protected"),
                ("first", "publish"),
                ("restart", "lookup"),
            ]
            assert (
                c.execute(
                    "select status from dbos.workflow_status where workflow_uuid='job'"
                ).fetchone()["status"]
                == "SUCCESS"
            )


if __name__ == "__main__":
    if len(sys.argv) == 1:
        main()
    else:
        asyncio.run(worker())
