"""Disposable integration probe. No project database, live model, or agent sandbox."""

import asyncio
import copy
import json
import os
import subprocess
import sys
import tempfile
import uuid
from importlib.metadata import version
from pathlib import Path

from dbos import DBOS, AsyncSQLAlchemyDatasource, DBOSClient, SendMessage
from pydantic_ai import Agent, Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database, docker

OWNER = uuid.UUID(int=101)
VERSION = "study-1"
SCHEMA = Path(__file__).with_name("schema.sql")
TOPIC = "resume/p1"


class Rollback(Exception):
    pass


def trace(kind):
    with Path("actual").open("a") as f:
        print(kind, file=f)


def model(messages, info):
    trace("model")
    return ModelResponse(parts=[TextPart("price=12")])


def job(name, task):
    return {
        "queue_name": "study",
        "workflow_name": name,
        "workflow_id": task,
        "app_version": VERSION,
    }


async def enqueue(conn, name, tid, *args):
    await conn.run_sync(
        lambda sync: client.enqueue_in_transaction(sync, job(name, tid), *args)
    )


async def admit(tid, abort=False):
    async with db.begin() as c:
        owner = tid == "root"
        await c.execute(
            text("""insert into study.task(id,owner_id,conversation_id,root_id,parent_id,request_key,started_at,pause_id)
                   values(:id,:who,'quote','root',:parent,:id,clock_timestamp(),:pause)"""),
            {
                "id": tid,
                "who": OWNER,
                "parent": None if owner else "root",
                "pause": None if tid == "price" else "p1",
            },
        )
        await c.execute(
            text("""insert into study.task_input(task_id,request_body,execution_spec,session_key)
                   values(:id,'{}','{}',:id)"""),
            {"id": tid},
        )
        if not owner:
            await c.execute(
                text(
                    """insert into study.delegation values('root','t1',:id,:id,false)"""
                ),
                {"id": tid},
            )
        if tid == "price":
            await enqueue(c, "publish", tid)
        else:
            await c.execute(
                text("""insert into study.pending_action(task_id,pause_id,call_id,kind,wait_mode,depends_on,payload)
                values(:id,'p1','call','wait','all',ARRAY['price'],'{}')"""),
                {"id": tid},
            )
            await enqueue(c, "waiter", tid, tid)
        if abort:
            raise Rollback


@DBOS.workflow()
async def waiter(tid):
    assert await DBOS.recv_async(topic=TOPIC, timeout_seconds=90) == "p1"
    return await accept(tid)


async def accept_results(tid):
    s = ds.sql_session()
    result = await s.scalar(
        text("""update study.task t set pause_id=null, revision=revision+1
        from study.pending_action a where t.id=:id and a.task_id=t.id and t.pause_id=a.pause_id and
        t.owner_id=:who and t.outcome is null and t.stop_requested_at is null and a.resolved_at is not null
        and not exists (select 1 from study.pending_action b where b.task_id=t.id and
                        b.pause_id=t.pause_id and b.resolved_at is null)
        returning a.resolution->>'head'"""),
        {"id": tid, "who": OWNER},
    )
    assert result
    # The two synthetic waiters need no more work in this fixture.
    await s.execute(
        text("""update study.task set outcome='succeeded',finished_at=clock_timestamp(),
             resolution='{}',revision=revision+1 where id=:id and owner_id=:who
             and outcome is null and stop_requested_at is null"""),
        {"id": tid, "who": OWNER},
    )
    return result


async def commit_price(conv, abort=False):
    s = ds.sql_session()
    assert (
        await s.scalar(
            text(
                "select id from study.task where id='root' and owner_id=:who for update"
            ),
            {"who": OWNER},
        )
        == "root"
    )
    conn = await s.connection()
    driver = (await conn.get_raw_connection()).driver_connection
    assert driver.is_in_transaction()
    store = PostgresConversationStore(connection=driver)
    entries = await store.save(conv, scope=str(OWNER))
    assert len(entries) == 2
    head = entries[-1].id
    if not abort:
        trace("business")
    result = json.dumps({"head": head})
    changed = await s.execute(
        text("""update study.task set outcome='succeeded',resolution=cast(:detail as jsonb),
                   finished_at=clock_timestamp(),revision=revision+1 where id='price' and root_id='root'
                   and owner_id=:who and outcome is null and stop_requested_at is null and writer_epoch=0
                   and revision=0 and pause_id is null"""),
        {"who": OWNER, "detail": result},
    )
    assert changed.rowcount == 1
    # In this fixture each batch depends only on price. General all/any requires checking every member.
    recipients = (
        (
            await s.execute(
                text("""update study.pending_action a set resolution=cast(:detail as jsonb),
              resolved_at=clock_timestamp() from study.task t where a.task_id=t.id and t.owner_id=:who and t.root_id='root'
              and t.outcome is null and t.stop_requested_at is null and a.pause_id=t.pause_id
              and a.depends_on @> ARRAY['price'] and a.resolved_at is null returning a.task_id"""),
                {"who": OWNER, "detail": result},
            )
        )
        .scalars()
        .all()
    )
    assert sorted(recipients) == ["peer", "root"]
    signals = [
        SendMessage(
            tid, "aborted" if abort else "p1", topic=TOPIC, idempotency_key=tid + "/p1"
        )
        for tid in sorted(recipients)
    ]
    await conn.run_sync(lambda sync: client.send_bulk_in_transaction(sync, signals))
    if abort:
        raise Rollback
    if os.environ["STAGE"] == "initial":
        event.listen(s.sync_session, "after_commit", lambda _: os._exit(76), once=True)
    return head


@DBOS.workflow()
async def publish():
    result = await agent.run(
        "quote", conversation=Conversation(conversation_id="price")
    )
    return await save_price(result.conversation)


async def initial():
    await admit("root")
    await admit("peer")
    try:
        await admit("price", True)
    except Rollback:
        pass
    assert await DBOS.get_workflow_status_async("price") is None
    async with db.begin() as c:
        for q in [
            "task where id='price'",
            "task_input where task_id='price'",
            "delegation where target_id='price'",
        ]:
            assert await c.scalar(text("select count(*) from study." + q)) == 0
        # Let the rollback control save a provisional price without starting a competing workflow.
        await c.execute(
            text("""insert into study.task(id,owner_id,conversation_id,root_id,parent_id,request_key,started_at)
                      values('price',:who,'quote','root','root','price',clock_timestamp())"""),
            {"who": OWNER},
        )
    print("rollback: no child, input, delegation or workflow", flush=True)
    # save() advances the in-memory revision before the outer transaction commits.
    proposal = Conversation(
        conversation_id="price",
        messages=[
            ModelRequest(parts=[UserPromptPart("discard")]),
            ModelResponse(parts=[TextPart("discard")]),
        ],
    )
    attempt = copy.deepcopy(proposal)
    for obj, expected in [
        (attempt, Rollback),
        (attempt, ConversationConflict),
        (copy.deepcopy(proposal), Rollback),
    ]:
        try:
            await save_price(obj, True)
        except expected:
            assert obj.revision is not None and proposal.revision is None
        else:
            raise AssertionError(f"missing {expected.__name__}")
    print(
        "retry: stale object conflicted; fresh copy reached rollback again", flush=True
    )
    async with db.begin() as c:
        assert (
            await c.scalar(
                text(
                    "select count(*) from study.pending_action where resolved_at is not null"
                )
            )
            == 0
        )
        assert await c.scalar(text("select count(*) from dbos.notifications")) == 0
        assert (
            await c.scalar(
                text("select count(*) from study.task where outcome is not null")
            )
            == 0
        )
        driver = (await c.get_raw_connection()).driver_connection
        assert (
            await PostgresConversationStore(connection=driver).load(
                "price", scope=str(OWNER)
            )
            is None
        )
        await c.execute(text("delete from study.task where id='price'"))
    print("rollback: no history, outcome, settled waits or notifications", flush=True)
    await admit("price")
    await DBOS.get_result_async("price")
    raise AssertionError("expected process exit after DB commit")


async def recovered():
    head = await DBOS.get_result_async("price")
    assert head and head == await DBOS.get_result_async(
        "peer"
    ) == await DBOS.get_result_async("root")
    async with db.begin() as c:
        assert (
            await c.scalar(
                text("select count(*) from study.task_phase where phase='succeeded'")
            )
            == 3
        )
        assert (
            await c.scalar(
                text(
                    "select count(*) from study.pending_action where resolution->>'head'=:head"
                ),
                {"head": head},
            )
            == 2
        )
        assert (
            await c.scalar(
                text("select resolution->>'head' from study.task where id='price'")
            )
            == head
        )
        driver = (await c.get_raw_connection()).driver_connection
        store = PostgresConversationStore(connection=driver)
        assert await store.load("price", scope="other") is None
        assert len(await store.load_entries("price", scope=str(OWNER))) == 2
        assert (await store.load_entries("price", scope=str(OWNER)))[-1].id == head
    assert Path("actual").read_text().splitlines() == ["model", "business"]
    print(
        "replay: 1 model, 1 business write, 2 identical receipt references, 3 successes"
    )


async def worker():
    global db, ds, save_price, accept, agent, client
    dsn = os.environ["TEST_DB"]
    db = create_async_engine(dsn.replace("postgresql://", "postgresql+asyncpg://"))
    ds = await AsyncSQLAlchemyDatasource.create(dsn, engine=db)
    save_price = ds.transaction(isolation_level="READ COMMITTED")(commit_price)
    accept = ds.transaction(isolation_level="READ COMMITTED")(accept_results)
    DBOS(
        config={
            "name": "task-study",
            "application_version": VERSION,
            "system_database_url": dsn,
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    agent = Agent(
        FunctionModel(model),
        name="quote",
        capabilities=[DBOSDurability(parallel_execution_mode="sequential")],
    )
    DBOS.launch()
    client = DBOSClient(system_database_url=dsn, application_name="task-study")
    try:
        await DBOS.register_queue_async("study", polling_interval_sec=0.1)
        async with asyncio.timeout(50):
            if os.environ["STAGE"] == "initial":
                await initial()
            else:
                await recovered()
    finally:
        client.destroy()
        await asyncio.to_thread(DBOS.destroy)
        await db.dispose()


def recovery(home, box, pw):
    for stage in ("initial", "recovered"):
        dsn, conn = connect(box, pw)
        with conn:
            if stage == "initial":
                conn.execute(SCHEMA.read_text())
            child = subprocess.run(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--worker"],
                cwd=home,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": str(home),
                    "STAGE": stage,
                    "TEST_DB": dsn,
                    "DBOS__VMID": "single",
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYDANTIC_AI_NO_VERSION_CHECK": "1",
                    "PYDANTIC_AI_NO_BANNER": "1",
                },
                timeout=75,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )
            output = child.stdout.decode().replace(pw, "***")
            if child.returncode != (76 if stage == "initial" else 0):
                raise RuntimeError(output[-3100:])
            print(output.strip())
            if stage == "initial":
                assert (
                    conn.execute(
                        "select phase from study.task_phase where id='price'"
                    ).fetchone()["phase"]
                    == "succeeded"
                )
                assert (
                    conn.execute(
                        "select status from dbos.workflow_status where workflow_uuid='price'"
                    ).fetchone()["status"]
                    == "PENDING"
                )
                assert (
                    conn.execute(
                        "select count(*) n from dbos.datasource_outputs where workflow_id='price'"
                    ).fetchone()["n"]
                    >= 1
                )
                print("after commit: business succeeded while workflow PENDING")
        if stage == "initial":
            docker("kill", box)
            docker("start", box)


def answer_rules():
    from pydantic_ai_harness.ask_user import (
        AskUserAnswer,
        AskUserRequest,
        AskUserResponse,
        Question,
        QuestionOption,
        ask_user_result,
    )

    question = Question(
        header="Region",
        question="Which region?",
        options=(QuestionOption(label="North"), QuestionOption(label="South")),
    )
    request = AskUserRequest(questions=(question,), id="call-1")
    yes = AskUserAnswer(header="Region", selected=("North",))
    assert ask_user_result(request, AskUserResponse(answers=(yes,))) == {
        "Region": ["North"]
    }
    custom = AskUserAnswer(header="Region", custom_answer="East")
    assert ask_user_result(request, AskUserResponse(answers=(custom,))) == {
        "Region": ["East"]
    }
    for invalid in [
        (),
        (yes, yes),
        (AskUserAnswer(header="Region", selected=("East",)),),
        (AskUserAnswer(header="Region", selected=("North", "South")),),
        (AskUserAnswer(header="Region", selected=("North",), custom_answer="East"),),
    ]:
        try:
            ask_user_result(request, AskUserResponse(answers=invalid))
        except ValueError:
            continue
        raise AssertionError(f"invalid answer accepted: {invalid}")
    print("ask_user_result: accepted both valid cases and rejected all 5 invalid cases")


if __name__ == "__main__":
    if "--worker" in sys.argv:
        asyncio.run(worker())
    else:
        print(
            {
                p: version(p)
                for p in (
                    "dbos",
                    "pydantic-ai-slim",
                    "pydantic-ai-harness",
                    "sqlalchemy",
                    "asyncpg",
                )
            }
        )
        answer_rules()
        with (
            tempfile.TemporaryDirectory(prefix="om-task-study-") as folder,
            database() as (test_box, password),
        ):
            recovery(Path(folder), test_box, password)
