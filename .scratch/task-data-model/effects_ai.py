"""Effects probe. Run at repo root with apps/server/.venv/bin/python -B.

All effects go to a temporary directory. A subprocess deliberately exits inside
a DBOS step. The parent opens that SQLite journal and awaits startup recovery.
Uses an in-memory MCP SDK server. No provider, VM, host command or app database.
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from contextlib import nullcontext
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

from dbos import DBOS, SetWorkflowID
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import McpError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from orchmesh.platform import agent as platform
from orchmesh.platform import (
    history,
    operations,
    remote_tools,
    transcript,
    workspace_tools,
)
from orchmesh.platform.coordination import Claim
from pydantic_ai import (
    Agent,
    CallDeferred,
    DeferredToolRequests,
    ModelRetry,
    RunContext,
    Tool,
    ToolFailed,
    UnexpectedModelBehavior,
    models,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.exceptions import RunTimedOut, ToolRetriesExceeded
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai.workspaces import LocalWorkspaceBackend, Workspace
from pytest import raises

HOME: Path
CHILD = len(sys.argv) == 3 and sys.argv[1] == "--crash-child"
SERVER = MCPServer("effects", log_level="CRITICAL")
REMOTE = "mcp__lab__book"
TOKEN = Claim("task", "task", UUID(int=1), "conversation", 1)
SPEC = {
    "name": REMOTE,
    "description": "Book a seat",
    "connection": "lab",
    "remote": "book",
    "schema": {
        "type": "object",
        "properties": {"ref": {"type": "string"}},
        "required": ["ref"],
        "additionalProperties": False,
    },
}


@dataclass(frozen=True)
class Deps:
    case: str
    token: Claim = TOKEN


def note(kind: str, **data: Any) -> None:
    event = {"kind": kind, **data}
    with (HOME / "effects.jsonl").open("a") as file:
        file.write(json.dumps(event) + "\n")


def events(kind: str) -> list[dict[str, Any]]:
    raw = (HOME / "effects.jsonl").read_text().splitlines()
    return [entry for row in raw if (entry := json.loads(row))["kind"] == kind]


def scripted(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    first = messages[0].parts[0]
    assert first.part_kind == "user-prompt" and isinstance(first.content, str)
    case = first.content
    n = sum(isinstance(m, ModelResponse) for m in messages)
    note("model/" + case, n=n)
    if case == "recover" and n == 0:
        return ModelResponse(
            parts=[
                ToolCallPart("plain", {}, "s"),
                ToolCallPart("dispatch", {}, "done"),
                ToolCallPart("book", {"ref": "ok"}, "mcp"),
                ToolCallPart("dispatch", {}, "interrupted"),
            ]
        )
    if case == "duplicate" and n == 0:
        return ModelResponse(
            parts=[ToolCallPart("dispatch", {}, "same") for _ in range(2)]
        )
    if case == "siblings" and n == 0:
        return ModelResponse(
            parts=[ToolCallPart("dispatch", {}, key) for key in ("review", "later")]
        )
    if case in ("native", "platform", "invalid", "large", "lost") and n == 0:
        args = {} if case == "invalid" else {"ref": case}
        return ModelResponse(
            parts=[ToolCallPart("book" if case == "native" else REMOTE, args, "same")]
        )
    if (
        n < (2 if case in ("two_steps", "repeat", "exhaust") else 1)
        and case != "recover"
    ):
        return ModelResponse(
            parts=[
                ToolCallPart("slow" if case == "timeout" else "dispatch", {}, "same")
            ]
        )
    return ModelResponse(parts=[TextPart("done")])


@SERVER.tool()
async def book(ref: str) -> str:
    note("mcp/" + ref)
    if ref in ("native", "platform", "failure"):
        # The server has already performed its effect before it returns isError.
        raise ToolError("No printable receipt")
    if ref == "large":
        return "x" * 129000
    return "booked"


def connection(*unused: Any) -> MCPToolset:
    return MCPToolset(FastMCPTransport(SERVER), id="native", prefer_tasks=False)


@DBOS.step()
async def nested(label: str) -> None:
    note("nested/" + label, step=DBOS.step_id)


async def plain() -> str:
    note("plain", step=DBOS.step_id)
    await nested("plain")
    return "static"


async def dispatch(ctx: RunContext[Deps]) -> str:
    case = ctx.deps.case
    label = ctx.tool_call_id if case == "recover" else case
    assert label and ctx.tool_call_id and DBOS.step_id is not None
    key = operations.identity(ctx.deps.token.turn_id, ctx.run_step, ctx.tool_call_id)
    note(
        "effect/" + label,
        step=DBOS.step_id,
        run_step=ctx.run_step,
        call=ctx.tool_call_id,
        key=key,
    )
    if case == "recover":
        await nested(label)
        if CHILD and label == "interrupted":
            os._exit(79)
    if case in ("feedback", "exhaust") or (case == "repeat" and ctx.run_step == 1):
        raise ModelRetry("No printable receipt")
    if case == "failed":
        raise ToolFailed("Rejected")
    if case == "pending" or (case == "siblings" and ctx.tool_call_id == "review"):
        raise CallDeferred(metadata={"operation_id": key})
    if case == "deadline":
        await asyncio.Event().wait()
    if case in ("no_retry", "retry") and len(events("effect/" + case)) == 1:
        raise ConnectionError("Lost response")
    return "dynamic"


async def slow() -> str:
    note("slow")
    await asyncio.Event().wait()
    raise AssertionError("should time out")


async def available(ctx: RunContext[Deps]) -> FunctionToolset[Deps]:
    return FunctionToolset(
        [
            Tool(dispatch, sequential=True, max_retries=1),
            Tool(slow, sequential=True, timeout=0.03),
            platform.tool(SPEC),
        ],
        id="authorized",
    )


class Observe(AbstractCapability[Deps]):
    async def wrap_tool_execute(self, ctx, *, call, tool_def, args, handler):
        label = f"{ctx.deps.case}/{call.tool_call_id}"
        note("before/" + label, step=DBOS.step_id)
        result = await handler(args)
        if ctx.deps.case == "twice":
            result = await handler(args)
        note("after/" + label, step=DBOS.step_id)
        return result


def runtime(retry: bool) -> Agent[Deps, str | DeferredToolRequests]:
    return Agent(
        FunctionModel(scripted),
        deps_type=Deps,
        name="retry_lab" if retry else "effects_lab",
        capabilities=[
            DBOSDurability(
                parallel_execution_mode="sequential",
                mcp_step_config={
                    "retries_allowed": retry,
                    "max_attempts": 2,
                    "interval_seconds": 0.01,
                    "preemptible": True,
                },
            ),
            Observe(),
        ],
        toolsets=[
            FunctionToolset([Tool(plain, sequential=True)], id="fixed"),
            DynamicToolset(available, per_run_step=False, id="catalog"),
            connection(),
        ],
        output_type=[str, DeferredToolRequests],
    )


NORMAL, RETRIES = runtime(False), runtime(True)


@DBOS.workflow()
async def run(case: str) -> bytes:
    agent = (
        RETRIES
        if case in ("retry", "feedback", "failed", "pending", "timeout")
        else NORMAL
    )
    result = await agent.run(
        case, deps=Deps(case), timeout=1.0 if case == "deadline" else None
    )
    return history.pack(result.conversation)


def replies(data: bytes) -> list[ToolReturnPart]:
    return [
        p
        for m in history.unpack(data).messages
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    ]


async def steps(wid: str) -> list[str]:
    return [r["function_name"] for r in await DBOS.list_workflow_steps_async(wid)]


async def recovery() -> None:
    async with asyncio.timeout(25):
        handle = await DBOS.retrieve_workflow_async("crash")
        data = await handle.get_result()
    assert [p.content for p in replies(data)] == [
        "static",
        "dynamic",
        "booked",
        "dynamic",
    ]
    journal = await steps("crash")
    print("Recovered workflow:", journal)
    assert journal.count("effects_lab__dynamic_toolset__catalog.call_tool") == 2
    assert journal.count("effects_lab__mcp_server__native.call_tool") == 1
    assert len([name for name in journal if name.endswith("nested")]) == 1
    assert len(events("model/recover")) == 2
    assert len(events("plain")) == 2 and all(r["step"] is None for r in events("plain"))
    assert len(events("nested/plain")) == 1
    assert len(events("effect/done")) == len(events("nested/done")) == 1
    assert len(events("mcp/ok")) == 1
    assert len(events("before/recover/done")) == len(events("after/recover/done")) == 2
    assert all(r["step"] is None for r in events("before/recover/done"))
    interrupted = events("effect/interrupted")
    assert len(interrupted) == len(events("nested/interrupted")) == 2
    assert interrupted[0] == interrupted[1]
    assert [r["step"] for r in events("nested/interrupted")] == [
        interrupted[0]["step"]
    ] * 2
    print(
        "Crash: static 2 (nested 1), completed dynamic 1 (hook 2), "
        "MCP 1, interrupted 2 (nested 2)"
    )
    before = (HOME / "effects.jsonl").read_bytes()
    with SetWorkflowID("crash"):
        assert await run("recover") == data
    assert before == (HOME / "effects.jsonl").read_bytes()


async def repeat() -> None:
    with raises(UnexpectedModelBehavior, match="duplicate"):
        await run("duplicate")
    assert not events("effect/duplicate")
    for case in ("two_steps", "repeat", "twice"):
        with SetWorkflowID(case):
            parts = replies(await run(case))
        assert [r.outcome for r in parts] == {
            "two_steps": ["success", "success"],
            "repeat": ["retried", "success"],
            "twice": ["success"],
        }[case]
        first, second = events("effect/" + case)
        assert first["call"] == second["call"] == "same"
        assert first["step"] != second["step"]
        assert (first["key"] == second["key"]) is (case == "twice")
        print(
            case,
            [r.outcome for r in parts],
            "same platform key:",
            first["key"] == second["key"],
        )
    with raises(ToolRetriesExceeded):
        await run("exhaust")
    assert len(events("effect/exhaust")) == 2
    data = await run("siblings")
    pause = history.unpack(data).deferred_tool_requests
    assert pause and [p.tool_call_id for p in pause.calls] == ["review"]
    assert [r.tool_call_id for r in replies(data)] == ["later"]
    assert len(events("effect/siblings")) == 2
    print("CallDeferred: subsequent sibling still ran in sequential mode")


async def retry() -> None:
    with raises(ConnectionError):
        await run("no_retry")
    assert len(events("effect/no_retry")) == 1
    (result,) = replies(await run("retry"))
    a, b = events("effect/retry")
    assert a == b and result.outcome == "success"
    for case in ("feedback", "failed", "timeout"):
        with SetWorkflowID(case):
            (reply,) = replies(await run(case))
        assert reply.outcome == ("failed" if case == "failed" else "retried")
        if case != "failed":
            assert reply.retry and reply.retry.cause == "model_retry"
        assert len(events("slow" if case == "timeout" else "effect/" + case)) == 1
        assert len(events("model/" + case)) == 2
        assert transcript.result(reply, None)["isError"] is False
        print(case, reply.outcome, reply.retry, "projection isError=False")
    paused = history.unpack(await run("pending")).deferred_tool_requests
    assert paused and platform.actions(paused)[0].kind == "review"
    assert len(events("effect/pending")) == 1
    with raises(RunTimedOut):
        async with asyncio.timeout(10):
            await run("deadline")
    assert len(events("effect/deadline")) == len(events("model/deadline")) == 1
    print(
        "DBOS retries off/on: ConnectionError 1/2, control flow 1 each, "
        "run deadline raised RunTimedOut"
    )


async def fake_record(service, token, key, name, args, result):
    note("record/" + args["ref"], key=key)
    return result


async def mcp() -> None:
    (native,) = replies(await run("native"))
    assert native.outcome == "retried" and len(events("mcp/native")) == 1
    async with MCPToolset(
        FastMCPTransport(SERVER), tool_error_behavior="failed"
    ) as server:
        with raises(ToolFailed):
            await server.direct_call_tool("book", {"ref": "failure"})
        with (
            patch.object(
                server.client, "call_tool", side_effect=McpError(-32602, "invalid")
            ),
            raises(ModelRetry),
        ):
            await server.direct_call_tool("book", {"ref": "protocol"})
        assert len(events("mcp/failure")) == 1 and not events("mcp/protocol")
    svc = SimpleNamespace(
        settings=None,
        db=SimpleNamespace(sessions=SimpleNamespace(begin=nullcontext)),
    )
    with (
        patch.object(platform, "current", return_value=svc),
        patch.object(remote_tools, "_connection", connection),
        patch.object(remote_tools, "authorized", AsyncMock(return_value=object())),
        patch.object(
            remote_tools, "profiles", AsyncMock(return_value=[{"serverName": "lab"}])
        ),
        patch.object(remote_tools, "intent", AsyncMock(return_value=None)) as intent,
        patch.object(remote_tools, "record", fake_record),
    ):
        for case, code in [
            ("invalid", "INVALID_ARGUMENTS"),
            ("platform", "MCP_ERROR"),
            ("large", "MCP_RESULT_SIZE"),
        ]:
            with SetWorkflowID(case):
                (result,) = replies(await run(case))
            assert result.outcome == "success" and isinstance(result.content, dict)
            assert result.content["error"] == code
            assert transcript.result(result, None)["isError"] is True
            if case == "invalid":
                intent.assert_not_awaited()
            else:
                assert len(events("mcp/" + case)) == len(events("record/" + case)) == 1
            names = await steps(case)
            assert not any("__mcp_server__native.call_tool" in name for name in names)
            assert names.count("effects_lab__dynamic_toolset__catalog.call_tool") == 1
        direct = MCPToolset.direct_call_tool

        async def lose_response(server, name, args):
            assert await direct(server, name, args) == "booked"
            raise TimeoutError

        with patch.object(MCPToolset, "direct_call_tool", lose_response):
            pending = history.unpack(await run("lost")).deferred_tool_requests
            assert pending and platform.actions(pending)[0].kind == "review"
            assert len(events("mcp/lost")) == 1 and not events("record/lost")
    print(
        "MCP isError: native retried, platform success/MCP_ERROR. "
        "Oversized success, timeout review"
    )


async def files() -> None:
    temp = HOME / "workspace"
    temp.mkdir()
    ws = Workspace(LocalWorkspaceBackend(temp))
    args = {"path": "note.txt", "content": "item"}
    edit = {"path": "note.txt", "old_text": "item", "new_text": "item!"}
    await workspace_tools.file_tool(ws, "write", args)
    for _ in range(2):
        await workspace_tools.file_tool(ws, "edit", edit)
    assert (temp / "note.txt").read_text() == "item!!"
    with raises(ModelRetry, match="Conflict"):
        await workspace_tools.file_tool(ws, "edit", {**edit, "expected_hash": "stale"})
    new = {**args, "path": "missing.txt", "expected_hash": "stale"}
    await workspace_tools.file_tool(ws, "write", new)
    assert (temp / "missing.txt").read_text() == "item"
    print("FileSystem: repeat edit -> item!!, stale edit refused, absent file created")


async def main(folder: Path) -> None:
    global HOME
    HOME = folder
    DBOS(
        config={
            "name": "effects_ai_probe",
            "system_database_url": f"sqlite:///{HOME / 'dbos.sqlite'}",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    DBOS.launch()
    try:
        if CHILD:
            with SetWorkflowID("crash"):
                await run("recover")
            raise AssertionError("expected child to exit before the tool returned")
        await recovery()
        await repeat()
        await retry()
        await mcp()
        await files()
    finally:
        DBOS.destroy()


if __name__ == "__main__":
    with models.override_allow_model_requests(False):
        if CHILD:
            asyncio.run(main(Path(sys.argv[2])))
        else:
            print(
                {
                    name: version(name)
                    for name in (
                        "pydantic-ai-slim",
                        "pydantic-ai-harness",
                        "dbos",
                        "fastmcp-slim",
                        "mcp",
                    )
                }
            )
            with tempfile.TemporaryDirectory() as directory:
                child = subprocess.run(
                    [sys.executable, "-B", __file__, "--crash-child", directory],
                    timeout=40,
                )
                assert child.returncode == 79
                asyncio.run(main(Path(directory)))
