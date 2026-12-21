"""Exercise actual Pydantic AI visibility, including persisted load records."""

from contextlib import aclosing
from dataclasses import replace

import pytest
from conftest import authenticated
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from scenarios import admit, configure, start

from orchmesh.platform import history, tools
from orchmesh.platform.builtin_skills import ensure_builtins
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.turn import BuiltinTools, Turn, prepare
from orchmesh.storage import Task


def plan(**permissions):
    return Turn(
        token=None,
        model={},
        instructions="current",
        prompt="hello",
        timeout=60,
        request_limit=10,
        builtin=BuiltinTools(**permissions),
    )


async def request(turn, *loads, conversation=None):
    views = []

    async def model(messages, info):
        views.append(({t.name for t in info.function_tools}, str(messages)))
        if len(views) <= len(loads):
            return ModelResponse(
                [ToolCallPart("load_capability", {"id": loads[len(views) - 1]})]
            )
        return ModelResponse([TextPart("done")])

    runtime = Agent(
        FunctionModel(model), deps_type=RunDeps, capabilities=tools.capabilities()
    )
    result = await runtime.run(
        turn.prompt,
        deps=RunDeps(None, turn),
        conversation=conversation,
        instructions=turn.instructions,
    )
    return result.conversation, views


async def test_only_authorized_capabilities_are_discoverable():
    _, [(basic, text)] = await request(plan())
    assert basic == {"search_knowledge"}
    assert "workspace" not in text and "authoring" not in text
    _, [(start, text), (end, _)] = await request(plan(has_skills=True), "workspace")
    assert start == {"search_knowledge", "read", "load_capability"}
    assert "collaboration" not in text and "authoring" not in text
    assert end - start == {"glob", "grep"}


async def test_loaded_tools_survive_resume_but_do_not_follow_the_next_task():
    turn = plan(collaboration=True, execution=True, agent_author=True)
    saved, [(basic, text), (loaded, expanded)] = await request(turn, "collaboration")
    assert "collaboration" in text and "work_key" not in text
    assert "work_key" in expanded
    assert loaded - basic == {
        "discover_agents",
        "list_agent_tasks",
        "start_agent_task",
        "wait_for_tasks",
        "get_task_result",
    }
    restored = history.unpack(history.pack(saved))
    _, [(resumed, _)] = await request(turn, conversation=restored)
    assert resumed == loaded
    previous = history.unpack(history.pack(saved))
    fresh = history.for_next_task(previous, len(previous.messages))
    assert len(fresh.messages) == len(saved.messages)
    assert "work_key" in str(previous.messages)
    _, [(reset, prompt)] = await request(
        replace(turn, prompt="later"), conversation=history.unpack(history.pack(fresh))
    )
    assert reset == basic and "work_key" not in prompt
    assert "hello" in prompt and "done" in prompt


@pytest.mark.parametrize(
    ("name", "expected", "hidden"),
    [
        (
            "agent-creator",
            {"find_skill", "save_agent_draft"},
            {"save_skill_draft", "write"},
        ),
        (
            "skill-creator",
            {"save_skill_draft", "write", "run_command"},
            {"save_agent_draft"},
        ),
    ],
)
async def test_explicit_builtin_preloads_only_its_own_workflow(
    app, name, expected, hidden
):
    manager = configure(app)
    async with manager.db.sessions.begin() as session:
        await ensure_builtins(session)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client, text=f"/{name} test")
        token = await start(manager, tid)
    async with manager.db.sessions() as session:
        task = await session.get(Task, tid)
        turn = await prepare(session, task, token)
        binding = next(b for b in task.definition["skills"] if b["name"] == name)
        binding["kind"] = "draft"
        copy = await prepare(session, task, token)
    saved, [(shown, prompt)] = await request(turn)
    assert expected <= shown and hidden.isdisjoint(shown)
    assert ("创建专用智能体" in prompt) == (name == "agent-creator")
    assert "scripts.package_skill" not in prompt
    assert not copy.preload and name not in copy.creators
    _, [(basic, prompt)] = await request(copy)
    assert expected.isdisjoint(basic) and "创建专用智能体" not in prompt
    reset = history.for_next_task(saved, len(saved.messages))
    _, [(fresh, prompt)] = await request(
        replace(turn, preload=(), prompt="thanks"), conversation=reset
    )
    assert expected.isdisjoint(fresh)
    assert "创建专用智能体" not in prompt


def test_native_search_evidence_stays_in_original_task_only():
    from pydantic_ai import Conversation
    from pydantic_ai.messages import (
        NativeToolSearchCallPart,
        NativeToolSearchReturnPart,
    )

    native = ModelResponse(
        [
            NativeToolSearchCallPart(args={"queries": ["stock"]}, tool_call_id="one"),
            NativeToolSearchReturnPart(
                content={"discovered_tools": [{"name": "stock"}]}, tool_call_id="one"
            ),
            TextPart("done"),
        ]
    )
    original = Conversation(messages=[native, native])
    projected = history.unpack(history.pack(history.for_next_task(original, 1)))
    call, result, reply = projected.messages[0].parts
    assert result.tool_call_id == call.tool_call_id
    assert not result.discovered_tools and reply.content == "done"
    assert projected.messages[1].parts[1].discovered_tools == [{"name": "stock"}]
    assert native.parts[1].discovered_tools == [{"name": "stock"}]


async def test_budget_is_checked_after_discovery_before_sending_a_large_schema():
    from types import SimpleNamespace

    from orchmesh.platform.agent import InspectRequest
    from orchmesh.platform.context import InputTooLarge

    spec = {
        "name": "mcp__stock__check",
        "connection": "stock",
        "remote": "check",
        "deferred": True,
        "description": "Check stock",
        "schema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "stock identifier " * 1700}
            },
        },
    }
    turn = replace(
        plan(),
        model={"context_window": 4096, "max_output_tokens": 1024},
        token=SimpleNamespace(task_id="test"),
        external=(spec,),
    )
    calls = []

    async def model(messages, info):
        calls.append({t.name for t in info.function_tools})
        return ModelResponse([ToolCallPart("search_tools", {"queries": ["stock"]})])

    runtime = Agent(
        FunctionModel(model),
        deps_type=RunDeps,
        capabilities=[*tools.capabilities(), InspectRequest()],
    )
    with pytest.raises(InputTooLarge):
        await runtime.run("check", deps=RunDeps(SimpleNamespace(live={}), turn))
    assert calls == [{"search_tools", "search_knowledge"}]
