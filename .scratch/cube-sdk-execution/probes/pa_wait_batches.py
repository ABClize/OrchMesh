"""Check compound Pydantic AI pauses and DBOS queue capacity with disposable data."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path
from typing import Literal

from dbos import DBOS, DBOSClient, SetWorkflowID
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests, DeferredToolResults
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.ask_user import (
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    ask_user_result,
)
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.append(str(ROOT / "apps/server/.venv/lib/python3.12/site-packages"))
from platform_recovery import connect, database, docker


def select_work(messages, info):
    results = {
        part.tool_call_id: part.content
        for m in messages
        for part in m.parts
        if isinstance(part, ToolReturnPart)
    }
    if "--worker" in sys.argv:
        with Path("model.txt").open("a") as out:
            print("resume" if results else "initial", file=out)
    if results:
        assert set(results) == {"pick", "early", "final"}, results
        assert "North" in str(results["pick"])
        assert results["early"] == {"price": "failed", "stock": "running"}
        assert results["final"] == {"price": "failed", "stock": "succeeded"}
        return ModelResponse(parts=[TextPart("report missing price")])
    return ModelResponse(
        parts=[
            ToolCallPart(
                "wait_for_tasks",
                {"task_ids": ["price", "stock"], "mode": "any"},
                tool_call_id="early",
            ),
            ToolCallPart(
                "wait_for_tasks",
                {"task_ids": ["price", "stock"], "mode": "all"},
                tool_call_id="final",
            ),
            ToolCallPart(
                "ask_user_question",
                {
                    "questions": [
                        {
                            "header": "Region",
                            "question": "Where?",
                            "options": [{"label": "North"}, {"label": "South"}],
                        }
                    ]
                },
                tool_call_id="pick",
            ),
        ]
    )


async def wait_for_tasks(task_ids: list[str], mode: Literal["any", "all"]):
    assert task_ids == ["price", "stock"]
    raise CallDeferred()


def build(durable):
    caps = [AskUser(answerer=None)]
    if durable:
        caps.append(DBOSDurability(parallel_execution_mode="sequential"))
    return Agent(
        FunctionModel(select_work),
        name="report" if durable else "check",
        capabilities=caps,
        tools=[wait_for_tasks],
        output_type=[str, DeferredToolRequests],
    )


def requests(result):
    assert isinstance(result.output, DeferredToolRequests)
    by_id = {c.tool_call_id: c for c in result.output.calls}
    assert set(by_id) == {"pick", "early", "final"}, by_id
    return by_id


def make_answer(call, label):
    answer = AskUserResponse(
        answers=(AskUserAnswer(header="Region", selected=(label,)),)
    )
    return ask_user_result(AskUserRequest.from_tool_call(call), answer)


async def partial():
    agent = build(False)
    pending = await agent.run("report")
    q = requests(pending)["pick"]
    try:
        await agent.run(
            message_history=pending.all_messages(),
            deferred_tool_results=DeferredToolResults(
                calls={"pick": make_answer(q, "North")}
            ),
        )
    except UserError as exc:
        assert "all deferred tool calls" in str(exc)
        print("partial result rejected:", str(exc))
    else:
        raise AssertionError("expected incomplete resume to fail")


@DBOS.step()
async def register(items):
    # Single-owner, single-root fixture. Locking and snapshots model one turn.
    assert items["early"]["mode"] == "any" and items["final"]["mode"] == "all"
    assert (
        items["early"]["task_ids"] == items["final"]["task_ids"] == ["price", "stock"]
    )
    with engine.begin() as c:
        initial = dict(
            c.execute(text("select id,status from job order by id for update")).all()
        )
        assert initial == {"price": "failed", "stock": "running"}
        for call, args in items.items():
            c.execute(
                text("""insert into pending(turn,call,request,result)
                    values (2,:call,CAST(:req AS jsonb),CAST(:out AS jsonb))
                    on conflict do nothing"""),
                {
                    "call": call,
                    "req": json.dumps(args),
                    "out": json.dumps(initial) if call == "early" else None,
                },
            )


@DBOS.step()
async def collected():
    with engine.connect() as c:
        results = dict(
            c.execute(text("select call,result from pending where turn=2")).all()
        )
        assert len(results) == 3 and all(v is not None for v in results.values())
        return results


@DBOS.workflow()
async def report():
    pause = await agent.run("report")
    items = requests(pause)
    await register({k: call.args_as_dict() for k, call in items.items()})
    signal = await DBOS.recv_async(topic="resume:2", timeout_seconds=60)
    assert signal == "ready"
    results = await collected()
    results["pick"] = make_answer(items["pick"], results["pick"])
    end = await agent.run(
        message_history=pause.all_messages(),
        deferred_tool_results=DeferredToolResults(calls=results),
    )
    assert end.output == "report missing price"
    return end.output


@DBOS.step()
async def deliver():
    # In this fixture, stock is always the last missing result. Send in the same transaction.
    with engine.begin() as c:
        c.execute(text("update job set status='succeeded' where id='stock'"))
        now = dict(c.execute(text("select id,status from job")).all())
        updated = c.execute(
            text(
                "update pending set result=CAST(:out AS jsonb) where turn=2 and call='final' and result is null"
            ),
            {"out": json.dumps(now)},
        )
        if updated.rowcount:
            assert (
                c.scalar(
                    text("select count(*) from pending where turn=2 and result is null")
                )
                == 0
            )
            client.send_in_transaction(
                c, "report", "ready", topic="resume:2", idempotency_key="report/2/ready"
            )


@DBOS.workflow()
async def stock():
    await deliver()
    return "done"


def prepare():
    with engine.begin() as c:
        c.execute(text("create table job(id text primary key, status text not null)"))
        c.execute(text("insert into job values ('price','failed'),('stock','running')"))
        c.execute(
            text(
                "create table pending(turn int, call text, request jsonb, result jsonb, primary key(turn,call))"
            )
        )
        c.execute(text("insert into pending values (1,'final',null,null)"))


def register_answer():
    with engine.begin() as c:
        reqs = dict(
            c.execute(
                text("select call,request from pending where turn=2 for update")
            ).all()
        )
        if not reqs:
            return False
        assert reqs["pick"]["questions"][0]["question"] == "Where?"
        assert (
            c.execute(
                text("delete from pending where turn=1 and call='final'")
            ).rowcount
            == 1
        )
        assert (
            c.execute(
                text("""update pending set result=to_jsonb('North'::text)
                              where turn=2 and call='pick' and result is null""")
            ).rowcount
            == 1
        )
        assert (
            c.scalar(text("select call from pending where turn=2 and result is null"))
            == "final"
        )
        client.send_in_transaction(
            c, "report", "stale", topic="resume:1", idempotency_key="report/1/late"
        )
        return True


async def worker():
    global agent, engine, client
    url = os.environ["DB_URL"]
    engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://"))
    DBOS(
        config={
            "name": "om-batches",
            "application_version": "b1",
            "system_database_url": url,
            "log_level": "ERROR",
            "enable_otlp": False,
        }
    )
    agent = build(True)
    DBOS.launch()
    client = DBOSClient(system_database_url=url, application_name="om-batches")
    try:
        async with asyncio.timeout(45):
            if os.environ["STAGE"] == "start":
                prepare()
                q = await DBOS.register_queue_async(
                    "jobs", polling_interval_sec=0.1, global_concurrency=1
                )
                with SetWorkflowID("report"):
                    await q.enqueue_async(report)
                while not register_answer():
                    if (
                        await DBOS.get_workflow_status_async("report")
                    ).status == "ERROR":
                        await DBOS.get_result_async("report")
                    await asyncio.sleep(0.05)
                with SetWorkflowID("stock"):
                    await q.enqueue_async(stock)
                for _ in range(10):
                    await asyncio.sleep(0.12)
                    assert (
                        await DBOS.get_workflow_status_async("report")
                    ).status == "PENDING"
                    assert (
                        await DBOS.get_workflow_status_async("stock")
                    ).status == "ENQUEUED"
                print(
                    "global limit 1: waiting report PENDING and stock ENQUEUED; answer and any saved",
                    flush=True,
                )
                os._exit(75)
            q = await DBOS.retrieve_queue_async("jobs")
            await q.set_global_concurrency_async(None)
            assert await DBOS.get_result_async("stock") == "done"
            assert await DBOS.get_result_async("report") == "report missing price"
            print(
                "recovered: all still tracked after old cleanup; three results consumed together, missing price visible",
                flush=True,
            )
    finally:
        client.destroy()
        await asyncio.to_thread(DBOS.destroy)
        engine.dispose()


def exercise(folder, box, pw):
    for stage in ("start", "recover"):
        dsn, db = connect(box, pw)
        with db:
            env = {
                "DB_URL": dsn,
                "PATH": os.environ["PATH"],
                "HOME": str(folder),
                "STAGE": stage,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYDANTIC_AI_NO_BANNER": "1",
                "PYDANTIC_AI_NO_VERSION_CHECK": "1",
                "DBOS__VMID": "om-batches",
            }
            proc = subprocess.run(
                [sys.executable, "-u", str(Path(__file__).resolve()), "--worker"],
                check=False,
                cwd=folder,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=70,
            )
            output = proc.stdout.decode().replace(pw, "***")
            if proc.returncode != (75 if stage == "start" else 0):
                raise RuntimeError(output[-2400:])
            print(output.strip())
            saved = {
                r["call"]: r["result"]
                for r in db.execute("select call,result from pending where turn=2")
            }
            assert (
                saved["early"] == {"price": "failed", "stock": "running"}
                and saved["pick"] == "North"
            )
            assert saved["final"] == (
                None if stage == "start" else {"price": "failed", "stock": "succeeded"}
            )
        if stage == "start":
            docker("kill", box)
            docker("start", box)
    decisions = (folder / "model.txt").read_text().splitlines()
    assert decisions == ["initial", "resume"], decisions
    print("model calls", decisions)


if __name__ == "__main__":
    if "--worker" in sys.argv:
        asyncio.run(worker())
    else:
        print(
            {p: version(p) for p in ("dbos", "pydantic-ai-slim", "pydantic-ai-harness")}
        )
        asyncio.run(partial())
        with (
            tempfile.TemporaryDirectory(prefix="om-batches-") as home,
            database() as (box, pw),
        ):
            exercise(Path(home), box, pw)
