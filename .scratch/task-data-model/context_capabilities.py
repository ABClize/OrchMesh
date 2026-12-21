"""Offline probes for the pinned Harness capabilities. No provider or database."""

import asyncio

from pydantic_ai import Agent, DeferredToolRequests, Tool, models
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai_harness import Memory
from pydantic_ai_harness.memory import InMemoryMemoryStore
from pydantic_ai_harness.permissions import PermissionRule, Permissions


async def notes():
    captures = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        captures.append((str(messages), info.instructions or ""))
        return ModelResponse(parts=[TextPart("OK")])

    model = FunctionModel(respond)
    data = InMemoryMemoryStore(
        {
            "a/main/MEMORY.md": "MARK_A_ONLY",
            "b/main/MEMORY.md": "MARK_B_ONLY",
            "a/other/MEMORY.md": "UNUSED_NOTE",
        }
    )
    reader = Agent(
        model,
        deps_type=str,
        capabilities=[Memory(data, namespace=lambda ctx: ctx.deps)],
    )
    a = await reader.run("First", deps="a", conversation_id="A")
    await reader.run("Second", deps="b", conversation_id="B")
    await Agent(model).run(
        "Third", conversation_id="C", message_history=a.all_messages()
    )
    await Agent(model).run("Fourth", conversation_id="D")
    marks = [("MARK_A_ONLY" in m, "MARK_B_ONLY" in m) for m, _ in captures]
    assert marks == [(True, False), (False, True), (True, False), (False, False)], marks
    assert all("MARK_" not in i and "UNUSED_NOTE" not in m for m, i in captures)
    print("PASS separate namespaces. Explicit history still carries old snapshot")


async def permissions(mode):
    effects = []
    requested = []

    async def act():
        effects.append("called")
        return "Recorded"

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if requested:
            return ModelResponse(parts=[TextPart("Done")])
        requested.append("store_note" in [t.name for t in info.function_tools])
        return ModelResponse(
            parts=[ToolCallPart("store_note", {"data": "test"}, "save")]
        )

    async def invoke(**kwargs):
        return await act()

    tool = Tool.from_schema(
        invoke,
        name="store_note",
        description="Test an unannotated tool",
        json_schema={
            "type": "object",
            "properties": {"data": {"type": "string"}},
            "required": ["data"],
            "additionalProperties": False,
        },
        takes_ctx=False,
        sequential=True,
    )
    rule = [] if mode == "default" else [PermissionRule(mode, tools=["store_note"])]
    agent = Agent(
        FunctionModel(respond),
        tools=[tool],
        capabilities=[Permissions("read-only", managed_rules=rule)],
        output_type=[str, DeferredToolRequests],
    )
    out = await agent.run("test")
    got = (requested[0], bool(effects), isinstance(out.output, DeferredToolRequests))
    print(mode, "visible / ran / pending", got)
    assert (
        got
        == {
            "default": (True, True, False),
            "ask": (True, False, True),
            "deny": (True, False, False),
        }[mode]
    )


async def main():
    with models.override_allow_model_requests(False):
        await notes()
        for mode in ("default", "ask", "deny"):
            await permissions(mode)


if __name__ == "__main__":
    asyncio.run(main())
