"""Run from the root with apps/server/.venv/bin/python -B <this file>.

Two delegates actually overlap. Only the function models and tools below run.
The workspace backend and the optional worker transport stay in memory.
"""

import asyncio
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from importlib.metadata import version

from pydantic_ai import Agent, RunContext, models
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RunUsage
from pydantic_ai.workspaces import Workspace, WorkspaceReadOnlyError
from pydantic_ai_harness.sub_agents import (
    DelegationWorkspaceRequest,
    InMemoryTransport,
    RemoteSubAgent,
    SubAgent,
    SubAgents,
    SubAgentWorker,
    TaskControl,
)


@dataclass
class MemoryDisk:
    name: str
    ref = None

    async def working_dir(self) -> str:
        return f"/{self.name}"


class Files(Workspace):
    def __init__(self, name: str):
        super().__init__(MemoryDisk(name))
        self.data = {f"/{name}/note": name.encode()}

    async def read_bytes(self, path: str) -> bytes:
        return self.data[await self.resolve(path)]

    async def write_bytes(self, path: str, data: bytes) -> None:
        self.data[await self.resolve(path)] = data


@dataclass
class Scope:
    tag: str
    marker: str = "empty"


def parent_only() -> str:
    raise AssertionError("Parent tool must never be invoked")


async def probe(mode: str) -> None:
    parent_scope, worker_scope = Scope("parent"), Scope("worker")
    parent_files, parent_usage = Files("parent"), RunUsage()
    forward_usage = mode not in {"separate_usage", "override"}
    contexts: dict[str, RunContext[Scope]] = {}
    readings: dict[str, tuple[str, str]] = {}
    resolved: list[str] = []
    both = asyncio.Barrier(2)
    written = asyncio.Event()

    async def inspect_scope(ctx: RunContext[Scope]) -> str:
        assert ctx.prompt in ("task-A", "task-B")
        name = str(ctx.prompt)[-1]
        contexts[name] = ctx
        assert ctx.user_id == (None if mode == "worker" else "user-probe")
        assert (ctx.deadline is None) == (mode == "worker")
        assert "private-metadata" not in repr(ctx.metadata)
        await both.wait()
        if name == "B":
            await written.wait()
        files = ctx.workspace
        note = await files.read_text("note") if files.attached else "absent"
        readings[name] = (ctx.deps.marker, note)
        if name == "A":
            ctx.deps.marker = "by-A"
            if files.attached:
                try:
                    await files.write_text("note", "by-A")
                except WorkspaceReadOnlyError:
                    assert mode == "read_only"
                else:
                    assert mode != "read_only"
            written.set()
        return f"tool-private-{name} {ctx.deps.tag} {readings[name]}"

    def make_child(name: str) -> Agent[Scope, str]:
        async def child(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            request = repr(messages)
            assert f"task-{name}" in request and "subagents.parent_message" in request
            assert "parent-secret" not in request and "private-metadata" not in request
            assert "user-probe" not in request
            assert "parent-secret" not in (info.instructions or "")
            assert f"child-{name}" in (info.instructions or "")
            assert {t.name for t in info.function_tools} == {"inspect_scope"}
            other = "B" if name == "A" else "A"
            for key in ("task", "tool-private", "child", "result"):
                assert f"{key}-{other}" not in request
            if len(messages) == 1:
                return ModelResponse(parts=[ToolCallPart("inspect_scope", {})])
            assert f"tool-private-{name}" in request
            return ModelResponse(parts=[TextPart(f"result-{name}")])

        return Agent(
            FunctionModel(child),
            name=name,
            deps_type=Scope,
            instructions=f"child-{name}",
            tools=[inspect_scope],
        )

    children = {name: make_child(name) for name in ("A", "B")}

    async def parent(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert {"delegate_task", "parent_only"} <= {t.name for t in info.function_tools}
        assert "parent-secret-history" in repr(messages)
        assert "parent-secret-input" in repr(messages)
        assert "parent-secret-bound" in (info.instructions or "")
        assert "parent-secret-run" in (info.instructions or "")
        if isinstance(messages[-1].parts[0], UserPromptPart):
            calls = []
            for name in children:
                args = {"agent_name": name, "task": f"task-{name}"}
                if mode == "resolver" and name == "B":
                    args["working_directory"] = "/B"
                calls.append(ToolCallPart("delegate_task", args, tool_call_id=name))
            return ModelResponse(parts=calls)
        returns = [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
        assert len(returns) == 2 and all(
            f"result-{p.tool_call_id}" in str(p.content) for p in returns
        ), returns
        assert "tool-private" not in repr(messages)
        assert "inspect_scope" not in repr(messages)
        return ModelResponse(parts=[TextPart("complete")])

    async def resolve(
        ctx: RunContext[Scope], request: DelegationWorkspaceRequest
    ) -> Workspace:
        assert request.directory == "/B" and request.agent_name == "B"
        resolved.append(request.agent_name)
        return Files("B")

    worker = None
    if mode == "worker":
        bus = InMemoryTransport()
        control = TaskControl(
            remote_agents=[
                RemoteSubAgent(name=n, can_ask_questions=False) for n in children
            ],
            transport=bus,
        )
        capability = SubAgents[Scope](task_control=control)
        server = SubAgentWorker(agents=children, deps=worker_scope, transport=bus)
        worker = asyncio.create_task(server.serve())
    else:
        capability = SubAgents(
            agents=[
                SubAgent(c, read_only=mode == "read_only") for c in children.values()
            ],
            forward_usage=forward_usage,
            workspace_resolver=resolve if mode == "resolver" else None,
        )
    lead = Agent(
        FunctionModel(parent),
        name="lead",
        deps_type=Scope,
        tools=[parent_only],
        instructions="parent-secret-bound",
        capabilities=[capability],
    )
    try:
        with ExitStack() as stack:
            if mode == "override":
                for name, agent in children.items():
                    stack.enter_context(
                        agent.override(deps=Scope(name), workspace=Files(name))
                    )
            result = await lead.run(
                "parent-secret-input",
                message_history=[
                    ModelRequest(parts=[UserPromptPart("parent-secret-history")]),
                    ModelResponse(parts=[TextPart("parent-secret-reply")]),
                ],
                instructions="parent-secret-run",
                user_id="user-probe",
                metadata={"label": "private-metadata"},
                timeout=8,
                usage=parent_usage,
                deps=parent_scope,
                workspace=parent_files,
            )
    finally:
        if worker is not None:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
    assert result.output == "complete"
    a, b = contexts["A"], contexts["B"]
    assert len({result.conversation_id, a.conversation_id, b.conversation_id}) == 3
    assert len({result.run_id, a.run_id, b.run_id}) == 3
    assert resolved == (["B"] if mode == "resolver" else [])
    if forward_usage and mode != "worker":
        assert a.usage is b.usage is parent_usage
    else:
        assert len({id(parent_usage), id(a.usage), id(b.usage)}) == 3
    if mode == "worker":
        assert a.deps is b.deps is worker_scope
    elif mode == "override":
        assert a.deps is not b.deps
        assert (a.deps.tag, b.deps.tag) == ("A", "B")
    else:
        assert a.deps is b.deps is parent_scope
    separate_parent = mode in {"override", "worker"}
    assert parent_scope.marker == ("empty" if separate_parent else "by-A")
    parent_note = await parent_files.read_text("note")
    changed = mode in {"default", "resolver", "separate_usage"}
    assert parent_note == ("by-A" if changed else "parent")
    expected = {
        "default": ("by-A", "by-A"),
        "separate_usage": ("by-A", "by-A"),
        "read_only": ("by-A", "parent"),
        "resolver": ("by-A", "B"),
        "override": ("empty", "B"),
        "worker": ("by-A", "absent"),
    }
    assert readings["B"] == expected[mode]
    assert result.usage.requests == (6 if forward_usage else 2)
    print(mode, "B saw", readings["B"], "parent requests", result.usage.requests)


async def delegate_to_self() -> None:
    """A fresh run can still have the parent's bound instructions and tools."""

    async def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        rules = info.instructions or ""
        tools = {t.name for t in info.function_tools}
        assert "agent-bound" in rules and "parent_only" in tools
        if "subagents.parent_message" in repr(messages):
            assert "parent-input" not in repr(messages)
            assert "selected-excerpt" in repr(messages)
            assert "run-only" not in rules and "delegate_task" not in tools
            return ModelResponse(parts=[TextPart("self-output")])
        assert "run-only" in rules and "delegate_task" in tools
        if "self-output" in repr(messages):
            return ModelResponse(parts=[TextPart("complete")])
        args = {"agent_name": "self", "task": "selected-excerpt"}
        return ModelResponse(parts=[ToolCallPart("delegate_task", args)])

    agent = Agent(
        FunctionModel(model),
        name="lead",
        instructions="agent-bound",
        tools=[parent_only],
        capabilities=[SubAgents(include_self=True, max_depth=2)],
    )
    result = await agent.run("parent-input selected-excerpt", instructions="run-only")
    assert result.output == "complete" and result.usage.requests == 3
    print("self saw the bound tool, bound instructions and selected excerpt")


async def explicit_history() -> None:
    """A separate conversation ID does not drop explicitly passed messages."""

    async def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert info.instructions == "new-instructions"
        assert not info.function_tools
        first = messages[0]
        assert isinstance(first, ModelRequest)
        assert first.instructions == "old-instructions"
        assert "old-system" in repr(messages) and "old-return" in repr(messages)
        assert "new-system" not in repr(messages)
        return ModelResponse(parts=[TextPart("complete")])

    agent = Agent(
        FunctionModel(model),
        name="recipient",
        instructions="new-instructions",
        system_prompt="new-system",
    )
    result = await agent.run(
        "continue",
        conversation_id="new",
        message_history=[
            ModelRequest(
                parts=[SystemPromptPart("old-system"), UserPromptPart("old-request")],
                instructions="old-instructions",
            ),
            ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="call")]),
            ModelRequest(
                parts=[ToolReturnPart("lookup", "old-return", tool_call_id="call")]
            ),
            ModelResponse(parts=[TextPart("old-reply")], conversation_id="original"),
        ],
    )
    assert result.conversation_id != "original" and result.output == "complete"
    print("explicit history kept the old system prompt and tool result")


async def main() -> None:
    models.ALLOW_MODEL_REQUESTS = False
    print(version("pydantic-ai-slim"), version("pydantic-ai-harness"))
    for mode in (
        "default",
        "separate_usage",
        "read_only",
        "resolver",
        "override",
        "worker",
    ):
        await asyncio.wait_for(probe(mode), timeout=10)
    await asyncio.wait_for(delegate_to_self(), timeout=10)
    await asyncio.wait_for(explicit_history(), timeout=10)


if __name__ == "__main__":
    asyncio.run(main())
