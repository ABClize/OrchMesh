"""Two child workflows, native AskUser, optional MCP, no online LLM.

Use the uv command in docs/research/pydantic-ai-runtime-20261218.md.
All application state is synthetic, on a new PostgreSQL instance.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

import asyncpg
import psycopg
from dbos import DBOS, SetWorkflowID
from pydantic import TypeAdapter
from pydantic_ai import Agent, Conversation
from pydantic_ai.capabilities import MCP, ToolSearch
from pydantic_ai.durable_exec.dbos import DBOSDurability, resolve_external_event
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.ask_user import AskUserAnswer, AskUserResponse
from pydantic_ai_harness.conversation_store import PostgresConversationStore

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database


def record(event, token=None):
    with psycopg.connect(os.environ["PROBE_URL"]) as c:
        c.execute(
            "INSERT INTO audit VALUES (%s,%s,%s)", (os.environ["STAGE"], event, token)
        )


async def ask(ctx, request, token):
    assert request.questions[0].header == "Region"
    record("question", token)


def model(messages, info):
    parts = [part for message in messages for part in message.parts]
    prompts = [p.content for p in parts if isinstance(p, UserPromptPart)]
    answers = [p for p in parts if isinstance(p, ToolReturnPart)]
    key = prompts[-1]
    if key == "stock" and os.environ.get("CATALOG"):
        visible = sorted(t.name for t in info.function_tools)
        parts_by_id = {a.tool_call_id: a.content for a in answers}
        if "search" not in parts_by_id:
            record("search", json.dumps(visible))
            assert "search_tools" in visible and not any(
                t.startswith("lookup_") for t in visible
            )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "search_tools", {"queries": ["shipment"]}, tool_call_id="search"
                    )
                ]
            )
        if "lookup" not in parts_by_id:
            record("lookup", json.dumps(visible))
            assert "lookup_shipment" in visible
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "lookup_shipment",
                        {"reference": "SHIP-4287"},
                        tool_call_id="lookup",
                    )
                ]
            )
        receipt = re.search("[a-f0-9]{16}", str(parts_by_id["lookup"]))
        assert receipt is not None
        answers = [a for a in answers if a.tool_call_id == "pick"]
        if answers:
            record("receipt after restart", receipt[0])
    if key == "stock" and not answers:
        record("B asks")
        assert "ask_user_question" in [t.name for t in info.function_tools]
        return ModelResponse(
            parts=[
                ToolCallPart(
                    "ask_user_question",
                    {
                        "questions": [
                            {
                                "header": "Region",
                                "question": "Which region?",
                                "options": [{"label": "North"}, {"label": "South"}],
                            }
                        ]
                    },
                    tool_call_id="pick",
                )
            ]
        )
    if key == "stock":
        assert (
            len(answers) == 1
            and answers[0].tool_call_id == "pick"
            and "North" in str(answers[0].content)
        )
        record("B answered")
        out = "North:5"
    elif key == "price":
        record("A completed")
        out = "12"
    elif key == "report 12 North:5":
        record("report")
        out = "Previous calculation: 60"
    else:
        assert key == "followup" and prompts == ["report 12 North:5", "followup"]
        assert [p.content for p in parts if isinstance(p, TextPart)] == [
            "Previous calculation: 60"
        ]
        record("history reused")
        out = "confirmed"
    return ModelResponse(parts=[TextPart(out)])


@DBOS.step()
async def load(cid):
    return await store.load(cid) or Conversation(conversation_id=cid)


@DBOS.step()
async def save(conversation):
    await store.save(conversation)


async def run_agent(prompt, cid):
    conv = await load(cid)
    result = await agent.run(prompt, conversation=conv)
    await save(result.conversation)
    return result.output


@DBOS.workflow()
async def child(job):
    return await run_agent(job, job)


@DBOS.workflow()
async def parent():
    with SetWorkflowID("child-a"):
        a = await DBOS.start_workflow_async(child, "price")
    with SetWorkflowID("child-b"):
        b = await DBOS.start_workflow_async(child, "stock")
    amount = await a.get_result()
    stock = await b.get_result()
    return await run_agent(f"report {amount} {stock}", "main")


@DBOS.workflow()
async def followup():
    return await run_agent("followup", "main")


async def worker():
    global agent, store
    dsn = os.environ["PROBE_URL"]
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4)
    store = PostgresConversationStore(pool)
    await store.load("main")
    DBOS(
        config={
            "name": "orch-trial",
            "application_version": "pa-v1",
            "system_database_url": dsn.replace(
                "postgresql://", "postgresql+psycopg://"
            ),
            "enable_otlp": False,
        }
    )
    extra = []
    if url := os.environ.get("CATALOG"):
        extra = [
            MCP(url=url, id="catalog", include_instructions=False),
            ToolSearch(
                strategy="keywords", tools=lambda ctx, t: t.name.startswith("lookup_")
            ),
        ]
    agent = Agent(
        FunctionModel(model),
        name="catalog_agent",
        capabilities=[DBOSDurability(), AskUser(answerer=ask, timeout=100), *extra],
    )
    DBOS.launch()
    try:
        if os.environ["STAGE"] == "first":
            with SetWorkflowID("root"):
                handle = await DBOS.start_workflow_async(parent)
            await handle.get_result()
            raise AssertionError("parent should still be waiting")
        with psycopg.connect(dsn) as c:
            token = c.execute(
                "SELECT token FROM audit WHERE event='question'"
            ).fetchone()[0]
        answer = AskUserResponse(
            answers=(AskUserAnswer(header="Region", selected=("North",)),)
        )
        payload = TypeAdapter(AskUserResponse).dump_python(answer, mode="json")
        await resolve_external_event(token, payload)
        assert await DBOS.get_result_async("root") == "Previous calculation: 60"
        with SetWorkflowID("next"):
            handle = await DBOS.start_workflow_async(followup)
        assert await handle.get_result() == "confirmed"
        assert (await store.load("main")).revision
    finally:
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        await pool.close()


def main(catalog=None):
    print(
        {
            key: version(key)
            for key in ["dbos", "pydantic-ai-slim", "pydantic-ai-harness"]
        }
    )
    with tempfile.TemporaryDirectory(prefix="om-pa-") as home, database() as (box, pwd):
        dsn, c = connect(box, pwd)
        c.execute("CREATE TABLE audit(stage text, event text,token text)")
        for stage in ("first", "restart"):
            log = Path(home) / f"{stage}.log"
            with log.open("wb") as out:
                p = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "worker"],
                    cwd=home,
                    env={
                        "HOME": home,
                        "PATH": os.environ["PATH"],
                        "PROBE_URL": dsn,
                        "STAGE": stage,
                        "CATALOG": catalog["url"] if catalog else "",
                        "DBOS__VMID": "pa-test-worker",
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    stdout=out,
                    stderr=out,
                )
            try:
                limit = time.monotonic() + 45
                while p.poll() is None and time.monotonic() < limit:
                    if (
                        stage == "first"
                        and c.execute(
                            "SELECT count(*) n FROM audit WHERE event='question'"
                        ).fetchone()["n"]
                    ):
                        status = {
                            r["id"]: r["status"]
                            for r in c.execute(
                                "SELECT workflow_uuid id,status FROM dbos.workflow_status"
                            )
                        }
                        steps = [
                            r["name"]
                            for r in c.execute(
                                "SELECT function_name name FROM dbos.operation_outputs WHERE workflow_uuid='child-b' ORDER BY function_id"
                            )
                        ]
                        if status.get("child-a") == "SUCCESS" and any(
                            s.endswith(".ask") for s in steps
                        ):
                            assert status["root"] == status["child-b"] == "PENDING"
                            print("before SIGKILL", status, steps, flush=True)
                            p.kill()
                            p.wait(timeout=5)
                            break
                    time.sleep(0.12)
                if p.returncode != (-9 if stage == "first" else 0):
                    raise RuntimeError(log.read_text().replace(pwd, "***")[-2600:])
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=6)
        rows = sorted(
            (r["stage"], r["event"]) for r in c.execute("SELECT stage,event FROM audit")
        )
        print("calls", rows)
        more = []
        if catalog:
            evidence = {
                r["event"]: r["token"]
                for r in c.execute("SELECT event,token FROM audit")
            }
            assert evidence["receipt after restart"] == catalog["receipt"]
            print("tool schemas", evidence["search"], "->", evidence["lookup"])
            more = [
                ("first", "search"),
                ("first", "lookup"),
                ("restart", "receipt after restart"),
            ]
        assert rows == sorted(
            more
            + [("first", k) for k in ["A completed", "B asks", "question"]]
            + [("restart", k) for k in ["B answered", "report", "history reused"]]
        )
        workflows = {
            r["id"]: r["status"]
            for r in c.execute(
                "SELECT workflow_uuid id,status FROM dbos.workflow_status"
            )
        }
        print("after recovery", workflows)
        assert all(
            workflows[k] == "SUCCESS" for k in ("root", "child-a", "child-b", "next")
        )
        c.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    elif sys.argv[1:] == ["--mcp"]:
        # The application agent is pure Python. Node runs only the project's test server.
        with (
            tempfile.TemporaryDirectory(prefix="om-mcp-") as tmp,
            subprocess.Popen(
                [
                    "node",
                    str(ROOT / "scripts/acceptance/mcp-catalog.mjs"),
                    str(ROOT / "apps/runtime"),
                    "30",
                ],
                cwd=tmp,
                env={"PATH": os.environ["PATH"], "HOME": tmp},
                stdout=subprocess.PIPE,
                text=True,
            ) as svc,
        ):
            try:
                info = json.loads(svc.stdout.readline())
                assert info["size"] == 30
                main(info)
            finally:
                svc.terminate()
                output, _ = svc.communicate(timeout=5)
            assert [json.loads(line) for line in output.splitlines()] == [
                {"correct": True}
            ]
            print("verified one correct call across restart")
    else:
        main()
