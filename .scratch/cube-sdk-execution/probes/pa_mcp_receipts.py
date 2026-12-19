"""Crash after a loopback MCP write but before its DBOS result checkpoint.

Uses scripted models, one standalone FastMCP service, a disposable PostgreSQL
and two worker processes. Only PostgreSQL runs in Docker. Never use real data.
"""

import asyncio
import logging
import os
import secrets
import socket
import sys
import tempfile
from pathlib import Path

import psycopg
import uvicorn
from dbos import DBOS, SetWorkflowID
from fastmcp import FastMCP
from pydantic_ai import Agent, CallDeferred, DeferredToolRequests, DeferredToolResults
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.append(str(ROOT / "apps/server/.venv/lib/python3.12/site-packages"))
from platform_recovery import connect, database, docker

CASES = ("plain", "dedup", "review", "recorded")
# These variables are only test assertions and failure injection latches.
blocked = set()
checked = set()
requests = []
effects = []


def service():
    server = FastMCP("temporary-reports")

    @server.tool
    def append_report(item: str, key: str = "") -> str:
        """Issue a synthetic receipt for one append."""
        assert item in CASES
        requests.append(item)
        if key:
            assert key == "job-" + item + "/v1/append"
            for subject, receipt in effects:
                if subject == item:
                    return receipt
        receipt = "receipt-" + secrets.token_hex(12)
        effects.append((item, receipt))
        return receipt

    return server.http_app(path="/mcp", stateless_http=True, json_response=True)


async def gate(ctx, forward, name, args):
    # This runs *inside* Pydantic AI's MCP step. One immutable operation per job.
    item = ctx.deps
    assert (
        DBOS.step_id is not None and name == "append_report" and args == {"item": item}
    )
    op = "job-" + item + "/v1/append"
    if item in ("review", "recorded"):
        with psycopg.connect(os.environ["DB_URL"]) as c:
            first = c.execute(
                "INSERT INTO operation VALUES (%s,NULL) ON CONFLICT DO NOTHING RETURNING id",
                (op,),
            ).fetchone()
            if not first:
                stored = c.execute(
                    "SELECT receipt FROM operation WHERE id=%s", (op,)
                ).fetchone()[0]
                if stored is None:
                    # Hand back a deferred request. No new model call or external call.
                    raise CallDeferred()
                return stored
    if item == "dedup":
        args = {**args, "key": op}
    result = await forward(name, args)
    assert isinstance(result, str) and result.startswith("receipt-"), type(result)
    if item == "recorded":
        with psycopg.connect(os.environ["DB_URL"]) as c:
            c.execute("UPDATE operation SET receipt=%s WHERE id=%s", (result, op))
    if os.environ["STAGE"] == "start":
        blocked.add(item)
        await asyncio.Event().wait()  # worker exits before this step can return
    return result


def model(messages, info):
    parts = [p for m in messages for p in m.parts]
    item = next(p.content for p in parts if isinstance(p, UserPromptPart))
    result = next((p.content for p in parts if isinstance(p, ToolReturnPart)), None)
    if result is not None:
        assert result.startswith("receipt-")
        return ModelResponse(parts=[TextPart(result)])
    assert item in CASES and "append_report" in {t.name for t in info.function_tools}
    return ModelResponse(
        parts=[ToolCallPart("append_report", {"item": item}, tool_call_id="issue")]
    )


@DBOS.step()
async def reconcile(item, receipt):
    assert item == "review" and receipt.startswith("receipt-")
    with psycopg.connect(os.environ["DB_URL"]) as c:
        saved = c.execute(
            "UPDATE operation SET receipt=%s WHERE id=%s AND (receipt IS NULL OR receipt=%s) RETURNING receipt",
            (receipt, "job-review/v1/append", receipt),
        ).fetchone()
        assert saved
        return saved[0]


@DBOS.workflow()
async def job(item):
    r = await agent.run(item, deps=item)
    if isinstance(r.output, DeferredToolRequests):
        assert item == "review"
        (call,) = r.output.calls
        assert call.tool_call_id == "issue"
        checked.add(item)
        answer = await DBOS.recv_async(topic="proof", timeout_seconds=40)
        receipt = await reconcile(item, answer)
        r = await agent.run(
            deps=item,
            message_history=r.all_messages(),
            deferred_tool_results=DeferredToolResults(
                calls={call.tool_call_id: receipt}
            ),
        )
    assert isinstance(r.output, str)
    return r.output


async def worker():
    global agent
    DBOS(
        config={
            "name": "mcp-receipts",
            "system_database_url": os.environ["DB_URL"],
            "application_version": "receipts-1",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    agent = Agent(
        FunctionModel(model),
        name="report",
        deps_type=str,
        output_type=[str, DeferredToolRequests],
        capabilities=[DBOSDurability(parallel_execution_mode="sequential")],
        toolsets=[
            MCPToolset(os.environ["LOCAL_TOOL"], id="reports", process_tool_call=gate)
        ],
    )
    DBOS.launch()
    async with asyncio.timeout(50):
        if os.environ["STAGE"] == "start":
            for item in CASES:
                with SetWorkflowID("job-" + item):
                    await DBOS.start_workflow_async(job, item)
            while blocked != set(CASES):
                await asyncio.sleep(0.05)
            print("all four calls received replies before checkpoint", flush=True)
            os._exit(75)
        while "review" not in checked:
            for item in CASES:
                assert (
                    await DBOS.get_workflow_status_async("job-" + item)
                ).status != "ERROR", item
            await asyncio.sleep(0.05)
        # The test driver acts as a reviewer with independent evidence.
        await DBOS.send_async(
            "job-review",
            os.environ["PROOF"],
            topic="proof",
            idempotency_key="checked-review",
        )
        for item in CASES:
            result = await DBOS.get_result_async("job-" + item)
            assert str(result).startswith("receipt-")
            Path(item + ".result").write_text(result)
        print(
            "review deferred, independent evidence accepted, jobs complete", flush=True
        )
    DBOS.destroy()


async def exercise(folder, url, box, pw):
    for stage in ("start", "recover"):
        dsn, c = connect(box, pw)
        with c:
            if stage == "start":
                c.execute("CREATE TABLE operation (id text PRIMARY KEY, receipt text)")
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).resolve()),
                "--worker",
                cwd=folder,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": str(folder),
                    "STAGE": stage,
                    "DB_URL": dsn,
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "DBOS__VMID": "mcp-probe",
                    "LOCAL_TOOL": url,
                    "PROOF": dict(effects).get("review", ""),
                    "PYDANTIC_AI_NO_BANNER": "1",
                    "PYDANTIC_AI_NO_VERSION_CHECK": "1",
                },
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                output = (
                    (await asyncio.wait_for(proc.communicate(), 80))[0]
                    .decode()
                    .replace(pw, "***")
                )
                if proc.returncode != (75 if stage == "start" else 0):
                    raise RuntimeError(output[-3200:])
                print(output[-250:].strip(), flush=True)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            if stage == "start":
                assert sorted(requests) == sorted(CASES) and len(effects) == 4
                assert (
                    c.execute(
                        "SELECT COUNT(*) n FROM dbos.workflow_status WHERE status='PENDING' AND workflow_uuid LIKE 'job-%'"
                    ).fetchone()["n"]
                    == 4
                )
        if stage == "start":
            docker("kill", box)
            docker("start", box)
    expected = {"plain": (2, 2), "dedup": (2, 1), "review": (1, 1), "recorded": (1, 1)}
    for item in CASES:
        receipts = [r for label, r in effects if label == item]
        counts = (requests.count(item), len(receipts))
        print(item, "calls, effects =", counts)
        assert (
            counts == expected[item]
            and (folder / (item + ".result")).read_text() == receipts[-1]
        )


async def main():
    with (
        tempfile.TemporaryDirectory(prefix="om-mcp-receipts-") as tmp,
        database() as (box, pw),
        socket.socket() as sock,
    ):
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
        server = uvicorn.Server(
            uvicorn.Config(service(), log_level="error", access_log=False)
        )
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if serving.done():
                    await serving
                    raise RuntimeError("MCP fixture failed")
                await asyncio.sleep(0.05)
            await exercise(Path(tmp), url, box, pw)
        finally:
            server.should_exit = True
            await serving


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    asyncio.run(worker() if "--worker" in sys.argv else main())
