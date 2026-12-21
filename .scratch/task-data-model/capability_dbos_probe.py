"""On-demand bundles and MCP search. Scripted local calls, disposable DBOS SQLite."""

import asyncio
import os
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from dbos import DBOS, SetWorkflowID
from orchmesh.platform import agent as platform
from orchmesh.platform import history, pauses, remote_tools
from orchmesh.storage import PendingAction
from pydantic_ai import (
    Agent,
    Capability,
    DeferredToolRequests,
    RunContext,
    Tool,
    UserError,
    models,
)
from pydantic_ai.capabilities import AbstractCapability, DynamicCapability, ToolSearch
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai_harness import AskUser

GROUP = "agent-creator"
BODY = "规则标记_CREATE_版本1"
DESC = "摘要标记_CREATE"
SAVE = "save_agent_draft"
LIST = "list_agent_drafts"
REMOTE = "mcp__erp__invoice"
LOAD = "load_capability"
SEARCH = "search_tools"
ASK = "ask_user_question"
BASE = "base_tool"
ARGS = {
    LOAD: {"id": GROUP},
    ASK: {
        "questions": [
            {
                "header": "报价",
                "question": "是否含税？",
                "options": [{"label": "含税"}, {"label": "未税"}],
            }
        ]
    },
    SEARCH: {"queries": ["发票", "save_agent_draft"]},
    SAVE: {"title": "对账助手"},
}
PLANS = {
    "hidden": [[SAVE]],
    "hidden_mcp": [[REMOTE]],
    "mix": [[SEARCH], [REMOTE], [LOAD], [SAVE]],
    "batch": [[LOAD, SAVE]],
    "no_mcp": [[LOAD], [SAVE]],
    "continued": [[SAVE]],
    "revoked": [[SAVE]],
    "denied": [[LOAD]],
    "slash": [[SAVE]],
    "runtime": [[LOAD], [SAVE]],
    "text_subclass": [[LOAD]],
    "inline": [[SAVE]],
    "hook": [[BASE], [SAVE]],
    "shortened": [[SAVE]],
    "dynamic_toolset": [[SAVE]],
    "attempt_mcp": [[REMOTE]],
    "regrant": [[SAVE]],
    "tool_load": [[BASE]],
    "unload": [[SAVE]],
    "orphan": [[SEARCH], [SAVE]],
    "still_unloaded": [[LOAD]],
    "question": [[LOAD], [ASK], [SAVE]],
}


@dataclass(frozen=True)
class Grant:
    level: Literal["write", "read", "none"] = "write"
    remote: bool = True
    shortcut: bool = False
    unload: bool = False
    hook: bool = False


@dataclass
class Request:
    names: set[str]
    body: bool
    desc: bool


# Only observations. No factory, hook or tool takes decisions from these lists.
requests: list[Request] = []
executions: list[str] = []
factories: list[str] = []


def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    parts = [p for m in messages for p in m.parts]
    prompt = next(
        p
        for p in reversed(parts)
        if isinstance(p, UserPromptPart)
        and isinstance(p.content, str)
        and p.content.startswith("probe/")
    )
    assert isinstance(prompt.content, str)
    case = prompt.content.removeprefix("probe/")
    index = sum(
        any(
            isinstance(p, ToolCallPart) and p.tool_call_id.startswith(case + "-")
            for p in msg.parts
        )
        for msg in messages
        if isinstance(msg, ModelResponse)
    )
    plan = PLANS.get(case, [])
    context = (info.instructions or "") + str(parts)
    requests.append(
        Request({t.name for t in info.function_tools}, BODY in context, DESC in context)
    )
    if index < len(plan):
        return ModelResponse(
            parts=[
                ToolCallPart(name, ARGS.get(name, {}), f"{case}-{index}-{name}")
                for name in plan[index]
            ]
        )
    return ModelResponse(parts=[TextPart("done")])


async def base_tool(ctx: RunContext[Grant]) -> str:
    """Try to load from inside a dynamic tool call."""
    if ctx.deps.hook:
        return "selected"
    try:
        return str(ctx.load_capability(GROUP))
    except UserError as exc:
        return str(exc)


async def invoice() -> str:
    """查发票。"""
    executions.append(REMOTE)
    return "invoice"


async def save(ctx: RunContext[Grant], title: str) -> str:
    """保存草稿。"""
    executions.append(SAVE)
    assert ctx.deps.level == "write"
    return title


async def drafts() -> str:
    """列出草稿。"""
    executions.append(LIST)
    return "drafts"


def creation_tools(ctx: RunContext[Grant]) -> list[Tool[Grant]]:
    result: list[Tool[Grant]] = []
    if ctx.deps.level != "none":
        result.append(Tool(drafts, name=LIST))
    if ctx.deps.level == "write":
        result.append(Tool(save, name=SAVE, sequential=True))
    return result


def catalog(ctx: RunContext[Grant]) -> FunctionToolset[Grant]:
    tools: list[Tool[Grant]] = [Tool(base_tool)]
    if ctx.deps.remote:
        tools.append(Tool(invoice, name=REMOTE))
    return FunctionToolset(tools, id="authorized")


async def mark(ctx: RunContext[Grant], definition: ToolDefinition) -> ToolDefinition:
    return replace(definition, capability_id=GROUP, defer_loading=True)


def unified(ctx: RunContext[Grant]) -> FunctionToolset[Grant]:
    factories.append("unified")
    tools = catalog(ctx)
    for tool in creation_tools(ctx):
        tool.prepare = mark
        tools.add_tool(tool)
    return tools


def authoring(ctx: RunContext[Grant]) -> FunctionToolset[Grant]:
    factories.append("tools")
    return FunctionToolset(creation_tools(ctx), id="local")


def group(ctx: RunContext[Grant], *, nested: bool = True) -> Capability[Grant] | None:
    factories.append("group")
    if ctx.deps.level == "none":
        return None
    return Capability(
        id=GROUP,
        description=DESC,
        instructions=BODY,
        defer_loading=True,
        tools=() if nested else creation_tools(ctx),
        toolsets=[DynamicToolset(authoring, per_run_step=False, id="nested")]
        if nested
        else [],
    )


@dataclass
class Guide(AbstractCapability[Grant]):
    def get_instructions(self) -> str:
        return BODY

    def get_description(self) -> str:
        return DESC


class Selection(AbstractCapability[Grant]):
    async def after_tool_execute(
        self, ctx: RunContext[Grant], *, call, tool_def, args, result
    ):
        if ctx.deps.hook and call.tool_name == BASE and ctx.deps.level != "none":
            ctx.load_capability(GROUP)
        return result

    async def before_run(self, ctx: RunContext[Grant]) -> None:
        if ctx.deps.shortcut and ctx.deps.level != "none":
            ctx.load_capability(GROUP)
        if ctx.deps.unload:
            ctx.unload_capability(GROUP, reloadable=False)


def build(kind: str, *, durable: bool):
    caps: list[AbstractCapability[Grant]] = []
    if durable:
        caps.append(DBOSDurability(parallel_execution_mode="sequential"))
    caps.extend(
        [
            AskUser(answerer=None),
            ToolSearch(
                strategy=remote_tools.search_catalog,
                tools=lambda ctx, t: t.name == REMOTE and ctx.deps.remote,
            ),
            Selection(),
        ]
    )
    if kind == "fixed":
        caps.append(
            Capability(
                id=GROUP,
                description=DESC,
                instructions=BODY,
                defer_loading=True,
                toolsets=[
                    DynamicToolset(authoring, per_run_step=False, id="authoring")
                ],
            )
        )
    if kind == "simple":
        caps.append(
            DynamicCapability(lambda ctx: group(ctx, nested=False), id="authoring")
        )
    if kind == "factory":
        caps.append(DynamicCapability(group, id="authoring"))
    return Agent(
        FunctionModel(model),
        name="probe_" + kind,
        deps_type=Grant,
        capabilities=caps,
        toolsets=[
            DynamicToolset(
                unified if kind == "single" else catalog,
                per_run_step=False,
                id="catalog",
            )
        ],
        output_type=[str, DeferredToolRequests],
    )


INITIAL = {ASK, BASE, LOAD, SEARCH}
LOADED = INITIAL | {LIST, SAVE}
REJECTED = {"text", "runtime", "dynamic_toolset"}


def verify(kind: str, case: str, grant: Grant, data: bytes, steps: list[str]) -> None:
    if kind == "runtime" and case in REJECTED:
        assert not data and not executions and not requests
        return
    # A resumed run completes the original question exchange.
    prefix = ("question" if case == "resume" else case) + "-"
    returns = [
        p
        for m in history.unpack(data).messages
        for p in m.parts
        if isinstance(p, ToolReturnPart) and p.tool_call_id.startswith(prefix)
    ]
    outcomes = [r.outcome for r in returns]
    first, last = requests[0], requests[-1]
    write = grant.level == "write"
    saves = case in {
        "mix",
        "continued",
        "regrant",
        "hook",
        "no_mcp",
        "slash",
        "inline",
    } or (case == "resume" and write)
    expected = ([REMOTE] if case == "mix" else []) + ([SAVE] if saves else [])
    assert executions == expected
    if saves:
        assert returns[-1].content == "对账助手"
    if kind != "plain":
        assert steps.count("model.request") == len(requests)
        calls = [s for s in steps if s.endswith(".call_tool")]
        invoked = [
            r.tool_name
            for r in returns
            if r.tool_name in {BASE, REMOTE, SAVE} and r.outcome == "success"
        ]
        if case == "inline":
            assert not calls
        else:
            assert calls == [
                "dynamic_toolset__authoring.call_tool"
                if name == SAVE and kind != "single"
                else "dynamic_toolset__catalog.call_tool"
                for name in invoked
            ]
    if case in {
        "idle",
        "hidden",
        "hidden_mcp",
        "shortened",
        "batch",
        "mix",
        "question",
        "hook",
        "tool_load",
        "text_subclass",
    }:
        assert first == Request(INITIAL, False, True)
    if case == "idle":
        assert not returns and len(requests) == 1
        assert factories == {
            "factory": ["group"],
            "simple": ["group"],
            "single": ["unified"],
        }.get(kind, [])
        if steps:
            assert steps == ["dynamic_toolset__catalog.get_tools", "model.request"]
    elif case in {"hidden", "hidden_mcp", "shortened"}:
        assert outcomes == ["retried"] and first == last
    elif case == "batch":
        assert outcomes == ["success", "retried"] and last.names == LOADED
    elif case == "mix":
        discovered = INITIAL | {REMOTE}
        loaded = LOADED | {REMOTE}
        assert [r.names for r in requests] == [
            INITIAL,
            discovered,
            discovered,
            loaded,
            loaded,
        ]
        assert [r.body for r in requests] == [False] * 3 + [True] * 2
        assert returns[0].content == {"discovered_tools": [{"name": REMOTE}]}
        assert outcomes == ["success"] * 4
        if steps:
            assert len(steps) == (13 if kind == "single" else 17)
        print(kind, "mixed workflow:", len(steps), "DBOS steps", factories)
        if steps:
            assert steps.count("dynamic_toolset__catalog.get_tools") == 6
            assert steps.count("dynamic_toolset__authoring.get_tools") == (
                0 if kind == "single" else 4
            )
    elif case == "no_mcp":
        assert first.names == INITIAL - {SEARCH} and last.names == LOADED - {SEARCH}
        assert outcomes == ["success"] * 2 and len(requests) == 3
    elif case in {"continued", "regrant"}:
        assert first.names == LOADED | {REMOTE} and first.body
    elif case == "revoked":
        assert outcomes == ["retried"] and first.body
        assert (LIST in first.names) == (grant.level == "read")
        assert not {SAVE, REMOTE, SEARCH} & first.names
        if grant.level == "none":
            assert (LOAD in first.names) == (kind in {"fixed", "plain"})
    elif case == "attempt_mcp":
        assert outcomes == ["retried"] and first.names == LOADED - {SEARCH}
    elif case == "denied":
        if kind in {"fixed", "plain"}:
            assert first.desc and last.body and outcomes == ["success"]
        else:
            assert not first.desc and not last.body and outcomes == ["retried"]
            assert LOAD not in first.names
        assert not {LIST, SAVE} & last.names
    elif case == "slash":
        assert first.names == LOADED and first.body and len(requests) == 2
    elif case == "tool_load":
        if kind == "plain":
            assert returns[0].content == "True" and last.names == LOADED
        else:
            assert "not supported inside a durable" in str(returns[0].content)
            assert last == first
    elif case == "hook":
        assert requests[1].names == LOADED and requests[1].body
    elif case in {"unload", "still_unloaded"}:
        assert first.body and SAVE in last.names and outcomes == ["retried"]
        if case == "still_unloaded":
            assert "no longer available" in str(returns[0].content)
    elif case == "question":
        assert last.names == LOADED and history.unpack(data).deferred_tool_requests
    elif case == "resume":
        assert not history.unpack(data).deferred_tool_requests
        assert [r.tool_name for r in returns] == [LOAD, ASK, SAVE]
        assert (SAVE in first.names) == write
        assert outcomes[-1] == ("success" if write else "retried")
    elif case == "orphan":
        assert LOAD not in first.names and SAVE in last.names
        assert SAVE in str(returns[0].content) and outcomes == ["success", "retried"]
    elif case == "text_subclass":
        assert last.body and last.names == INITIAL
    elif case == "inline":
        assert SAVE in first.names
    else:
        raise AssertionError(case)


async def main() -> None:
    if os.getenv("DBOS__CLOUD") == "true":
        raise RuntimeError("Local test only")
    for pkg, expected in (
        ("pydantic-ai-slim", "2.83.0"),
        ("pydantic-ai-harness", "0.83.0"),
        ("dbos", "3.9.0"),
    ):
        assert version(pkg) == expected
    runtimes = {
        key: build(key, durable=True)
        for key in ("fixed", "factory", "runtime", "single", "simple")
    }
    ordinary = build("fixed", durable=False)

    @DBOS.workflow()
    async def run(
        kind: str, case: str, grant: Grant, packed: bytes | None = None
    ) -> bytes:
        runtime = runtimes[kind]
        extra: list[AbstractCapability[Grant]] = []
        toolsets = []
        if case == "text_subclass" or (
            kind == "single" and grant.level != "none" and case != "orphan"
        ):
            extra.append(Guide(id=GROUP, defer_loading=True))
        elif case == "inline":
            toolsets.append(FunctionToolset([Tool(save, name=SAVE)], id="at_runtime"))
        elif case == "dynamic_toolset":
            toolsets.append(DynamicToolset(authoring, id="at_runtime"))
        elif kind == "runtime":
            extra.append(
                Capability(
                    id=GROUP,
                    description=DESC,
                    instructions=BODY,
                    defer_loading=True,
                    tools=[] if case == "text" else [Tool(save, name=SAVE)],
                )
            )
        conversation = history.unpack(packed) if packed else None
        answer = None
        if case == "resume":
            assert conversation and (pending := conversation.deferred_tool_requests)
            (action,) = platform.actions(pending)
            row = PendingAction(call_id=action.call_id, payload=action.payload)
            reply = pauses.validate_answer(
                row, {"answers": [{"id": "报价", "selected": ["含税"]}]}
            )["result"]
            answer = pending.build_results(calls={action.call_id: reply})
        try:
            result = await runtime.run(
                "probe/" + case if not answer else None,
                deps=grant,
                conversation=conversation,
                capabilities=extra,
                toolsets=toolsets,
                deferred_tool_results=answer,
            )
        except UserError as exc:
            if kind != "runtime" or case not in REJECTED:
                raise
            expected = (
                "cannot be added at runtime"
                if case == "dynamic_toolset"
                else "Capabilities added per-run inside a DBOS workflow"
            )
            assert expected in str(exc)
            return b""
        if case == "question":
            assert isinstance(result.output, DeferredToolRequests)
        else:
            assert result.output == "done"
        return history.pack(result.conversation)

    async def check(
        kind: str, case: str, grant: Grant = Grant(), packed: bytes | None = None
    ) -> bytes:
        requests.clear()
        executions.clear()
        factories.clear()
        if kind == "plain":
            result = await ordinary.run(
                "probe/" + case,
                deps=grant,
                conversation=history.unpack(packed) if packed else None,
            )
            data = history.pack(result.conversation)
            steps = []
        else:
            key = kind + "-" + case + "-" + grant.level
            with SetWorkflowID(key):
                data = await run(kind, case, grant, packed)
            steps = [
                s["function_name"].removeprefix("probe_" + kind + "__")
                for s in await DBOS.list_workflow_steps_async(key)
            ]
        verify(kind, case, grant, data, steps)
        return data

    with TemporaryDirectory() as tmp:
        DBOS(
            config={
                "name": "capability_probe",
                "system_database_url": f"sqlite:///{Path(tmp) / 'dbos.sqlite'}",
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        DBOS.launch()
        try:
            for kind in ("plain", "fixed", "factory", "single", "simple"):
                await check(kind, "idle")
                await check(kind, "hidden")
                await check(kind, "hidden_mcp")
                await check(kind, "tool_load")
                await check(kind, "batch")
                await check(kind, "no_mcp", Grant(remote=False))
                mixed = await check(kind, "mix")
                await check(kind, "continued", Grant(), mixed)
                await check(kind, "revoked", Grant("read", remote=False), mixed)
                revoked = await check(
                    kind, "revoked", Grant("none", remote=False), mixed
                )
                await check(kind, "regrant", Grant(), revoked)
                await check(kind, "attempt_mcp", Grant(remote=False), mixed)
                await check(kind, "hook", Grant(hook=True))
                convo = history.unpack(mixed)
                convo.new_message_index = len(convo.messages)
                await check(
                    kind,
                    "shortened",
                    Grant(),
                    history.pack(history.window(convo, len(convo.messages))),
                )
                await check(kind, "denied", Grant("none"))
                await check(kind, "slash", Grant(shortcut=True))
                unloaded = await check(kind, "unload", Grant(unload=True), mixed)
                await check(kind, "still_unloaded", Grant(), unloaded)
                if kind != "plain":
                    pending = await check(kind, "question")
                    await check(kind, "resume", Grant(), pending)
                    await check(kind, "resume", Grant("none"), pending)
                    key = kind + "-mix-write"
                    steps = await DBOS.list_workflow_steps_async(key)
                    assert steps[-1]["function_name"].endswith("model.request")
                    executions.clear()
                    requests.clear()
                    factories.clear()
                    handle = await DBOS.fork_workflow_async(
                        key, steps[-1]["function_id"]
                    )
                    result = await asyncio.wait_for(handle.get_result(), 15)
                    assert history.unpack(result).messages
                    assert not executions and len(requests) == 1
                    assert requests[0].names == LOADED | {REMOTE} and requests[0].body
                    assert (
                        factories
                        == {
                            "fixed": ["tools"],
                            "simple": ["group"],
                            "factory": ["group", "tools"],
                            "single": ["unified"],
                        }[kind]
                    )
                    print(kind, "fork: one model request, no repeated tool executions")
                print("PASS", kind)
            await check("single", "orphan")
            await check("runtime", "runtime")
            await check("runtime", "text")
            await check("runtime", "text_subclass")
            await check("runtime", "inline")
            await check("runtime", "dynamic_toolset")
            print("PASS missing group and runtime restrictions")
        finally:
            DBOS.destroy()


if __name__ == "__main__":
    with models.override_allow_model_requests(False):
        asyncio.run(main())
