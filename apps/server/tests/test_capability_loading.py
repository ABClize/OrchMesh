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


async def test_handoff_guidance_is_scoped_to_loaded_collaboration():
    turn = plan(collaboration=True)
    _, [(basic, catalog), (loaded, guidance)] = await request(turn, "collaboration")
    assert "start_agent_task" in loaded - basic
    for detail in (
        "can_delegate=true",
        "核对完整原文",
        "核对分工",
        "助手名称和分工",
        "内部任务编号",
    ):
        assert detail not in catalog and detail in guidance
    definitions = {
        t.name: t.tool_def for t in tools.functions("collaboration", turn.builtin)
    }
    schema = definitions["start_agent_task"].parameters_json_schema
    task = schema["properties"]["task"]["description"]
    assert "no parent conversation" in task and "deliverable" in task


async def test_independent_review_requires_a_fresh_assignment_and_evidence():
    _, [_, (_, guidance)] = await request(plan(collaboration=True), "collaboration")
    assert "独立复核" in guidance and "新证据" in guidance
    assert "不填 share_as" in guidance and "不复用" in guidance


async def test_check_scope_and_join_before_requesting_an_existing_result():
    _, [_, (_, guidance)] = await request(plan(collaboration=True), "collaboration")
    assert "先用 list_agent_tasks" in guidance and "范围" in guidance
    assert "can_reuse" in guidance and "先用 reuse_agent_task" in guidance
    assert "assigned" in guidance and "直接用 get_task_result" in guidance
    assert "next_tool" in guidance and "只看进度" in guidance


async def test_numbers_alone_do_not_require_a_structured_delivery():
    _, [_, (_, guidance)] = await request(plan(collaboration=True), "collaboration")
    assert "数字" in guidance and "文字结论用 report" in guidance
    assert "原文用 original" in guidance
    assert "检查 JSON 字段" in guidance and "才用 structured" in guidance
    assert "result_schema" in guidance
    assert "来源能提供" in guidance and "凭证编号" in guidance


async def test_discovery_is_visible_before_asking_for_missing_information():
    _, [(_, catalog), (_, guidance)] = await request(
        plan(collaboration=True), "collaboration"
    )
    assert "已有分工" in catalog and "查找" in catalog
    assert "缺少必要" in guidance and "别重复询问" in guidance
    assert "私下回答" in guidance and "private_to_caller" in guidance


async def test_loaded_tools_survive_resume_but_do_not_follow_the_next_task():
    turn = plan(collaboration=True, execution=True, agent_author=True)
    saved, [(basic, text), (loaded, expanded)] = await request(turn, "collaboration")
    assert "collaboration" in text and "share_as" not in text
    assert "share_as" in expanded
    assert loaded - basic == {
        "discover_agents",
        "list_agent_tasks",
        "start_agent_task",
        "reuse_agent_task",
        "wait_for_tasks",
        "get_task_result",
    }
    restored = history.unpack(history.pack(saved))
    _, [(resumed, _)] = await request(turn, conversation=restored)
    assert resumed == loaded
    previous = history.unpack(history.pack(saved))
    fresh = history.for_next_task(previous, len(previous.messages))
    assert len(fresh.messages) == 2 < len(saved.messages)
    assert "share_as" in str(previous.messages)
    _, [(reset, prompt)] = await request(
        replace(turn, prompt="later"), conversation=history.unpack(history.pack(fresh))
    )
    assert reset == basic and "share_as" not in prompt
    assert "hello" in prompt and "done" in prompt


async def test_trial_and_publication_are_discoverable_without_a_slash_command(app):
    manager = configure(app)
    async with manager.db.sessions.begin() as session:
        await ensure_builtins(session)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client, text="帮我把刚改好的助手上线")
        token = await start(manager, tid)
    async with manager.db.sessions() as session:
        turn = await prepare(session, await session.get(Task, tid), token)

    _, [(initial, catalog), (loaded, guidance)] = await request(turn, "authoring")
    assert "单独加载 authoring" in turn.instructions
    assert "指定了资料来源" not in turn.instructions + catalog
    assert "指定了资料来源" in guidance and "保存草稿" in guidance
    assert "试运行" in catalog and "发布确认" in catalog
    assert "save_agent_draft" not in initial and "expected_revision" not in catalog
    assert loaded - initial == {
        "list_agent_drafts",
        "save_agent_draft",
        "find_skill",
        "inspect_skill",
        "list_mcp_servers",
    }
    assert "expected_revision" in guidance and "changed_fields" in guidance
    assert "`definition`" not in guidance
    assert 'action="trial"' in guidance and 'action="publish"' in guidance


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
    assert ("--static" in prompt) == (name == "skill-creator")
    assert "scripts.package_skill" not in prompt
    assert not copy.preload and name not in copy.creators
    _, [(basic, prompt)] = await request(copy)
    assert expected.isdisjoint(basic) and "创建专用智能体" not in prompt
    assert "--static" not in prompt
    reset = history.for_next_task(saved, len(saved.messages))
    _, [(fresh, prompt)] = await request(
        replace(turn, preload=(), prompt="thanks"), conversation=reset
    )
    assert expected.isdisjoint(fresh)
    assert "--static" not in prompt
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
    (reply,) = projected.messages[0].parts
    assert reply.content == "done"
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


async def test_compatible_creator_uses_exact_packaged_revision_or_stays_unavailable(
    app,
):
    import json
    from importlib.resources import files

    manager = configure(app)
    async with manager.db.sessions.begin() as session:
        await ensure_builtins(session)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client, text="/agent-creator test")
        token = await start(manager, tid)
    old = json.loads(
        files("orchmesh")
        .joinpath("resources/default-skills/agent-creator-v1.json")
        .read_text()
    )
    async with manager.db.sessions() as session:
        task = await session.get(Task, tid)
        binding = next(
            b for b in task.definition["skills"] if b["name"] == "agent-creator"
        )
        binding["revision"] = old["revision"]
        legacy = await prepare(session, task, token)
        binding["revision"] = "unavailable"
        missing = await prepare(session, task, token)
    _, [(shown, prompt)] = await request(legacy)
    assert "save_agent_draft" in shown and "创建与修改智能体" in prompt
    assert "创建专用智能体" not in prompt
    _, views = await request(missing, "authoring")
    assert "单独加载 authoring" not in missing.instructions
    assert all("save_agent_draft" not in tools for tools, _ in views)


async def test_discovery_does_not_steer_background_work_to_a_blocking_child():
    turn = plan(collaboration=True, background=True)
    _, [(basic, _), (loaded, guide)] = await request(turn, "collaboration")
    assert "start_background_task" in basic
    assert {"discover_agents", "start_agent_task"} <= loaded - basic
    assert "start_background_task" in guide
    assert "用返回的 ID 调用 start_agent_task" not in guide
    definitions = {
        t.name: t.tool_def for t in tools.functions("collaboration", turn.builtin)
    }
    assert "for start_agent_task" not in definitions["discover_agents"].description
    assert "blocking" in definitions["start_agent_task"].description
