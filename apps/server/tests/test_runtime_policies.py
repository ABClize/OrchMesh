"""Runtime policy at the actual agent, model and operation seams."""

import pickle
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from pydantic_ai import (
    Agent,
    Conversation,
    DeferredToolRequests,
    ModelResolutionContext,
    RunContext,
)
from pydantic_ai.messages import ModelRequest, ToolCallPart
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.usage import RunUsage
from scenarios import admit, configure, start
from test_models import profiles

from orchmesh.models import http_client, resolve_provider
from orchmesh.platform import agent, history, remote_tools, tools
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.operations import OperationConflict, identity
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.turn import prepare, prepare_input
from orchmesh.storage import Task


@pytest.mark.parametrize(
    "error",
    [PlatformToolError("MCP_REVOKED", "此任务使用的授权已失效。"), OperationConflict()],
)
def test_tool_error_survives_durable_step_replay(error):
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is type(error)
    assert restored.code == error.code
    assert restored.public_message == error.public_message
    assert str(restored) == f"{error.code}: {error.public_message}"


@pytest.mark.parametrize(
    "api,expected",
    [
        ("openai-completions", "OpenAIChatModel"),
        ("openai-responses", "OpenAIResponsesModel"),
        ("anthropic-messages", "AnthropicModel"),
    ],
)
async def test_provider_receives_explicit_capacity_and_keeps_credentials_local(
    app, api, expected
):
    profile = profiles()[0].model_copy(
        update={"api": api, "max_output_tokens": 400, "context_window": 2048}
    )
    async with http_client(app.state.manager.settings) as client:
        model = resolve_provider(client, profile, "high")
        assert type(model).__name__ == expected
        assert model.settings["max_tokens"] == 400
        route = profile.snapshot("high")
        assert "private" not in str(route)
        assert route["context_window"] == 2048


@pytest.mark.parametrize("reasoning,enabled", [("off", False), ("high", True)])
async def test_deepseek_adapter_keeps_reasoning_for_provider(app, reasoning, enabled):
    profile = profiles()[0].model_copy(update={"thinking_format": "deepseek"})
    async with http_client(app.state.manager.settings) as client:
        model = resolve_provider(client, profile, reasoning)
        assert model.settings["extra_body"]["thinking"]["type"] == (
            "enabled" if enabled else "disabled"
        )
        assert model.profile["openai_chat_thinking_field"] == "reasoning_content"


async def admitted_turn(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(service, client)
        token = await start(service, tid)
    async with service.db.sessions() as session:
        task = await session.get(Task, tid)
        assert task
        return service, await prepare(session, task, token)


async def test_changed_model_endpoint_cannot_take_over_an_admitted_request(app):
    service, turn = await admitted_turn(app)
    model = service.settings.models[0]
    ctx = ModelResolutionContext(agent=Mock(spec=Agent), deps=RunDeps(service, turn))
    async with http_client(service.settings) as client:
        service.http = client
        assert agent.resolve(ctx, "orchmesh:task").model_name == "test-model"
    service.settings.models = [
        model.model_copy(update={"base_url": "https://other.invalid"})
    ]
    with pytest.raises(ValueError, match="changed"):
        agent.resolve(ctx, "orchmesh:task")
    with pytest.raises(ValueError, match="Unexpected"):
        agent.resolve(ctx, "orchmesh:unit")


async def test_deadline_is_frozen_and_resuming_does_not_repeat_the_prompt(
    app,
):
    app.state.manager.settings.run_timeout = 42
    app.state.manager.settings.task_request_limit = 6
    service, turn = await admitted_turn(app)
    engine = Mock(spec=Agent)
    await agent.run(engine, service, turn, Conversation(), None)
    assert engine.run.await_args.kwargs["timeout"] == 42
    assert engine.run.await_args.args == (turn.prompt,)
    assert "model" not in engine.run.await_args.kwargs
    assert engine.run.await_args.kwargs["deps"] == RunDeps(service, turn)
    service.settings.run_timeout = 120
    service.settings.task_request_limit = 19
    batch = DeferredToolRequests(
        calls=[ToolCallPart("ask_user_question", {}, "question")]
    )
    saved = Conversation(deferred_tool_requests=batch)
    await agent.run(engine, service, turn, saved, {"question": "yes"})
    assert engine.run.await_args.kwargs["timeout"] == 42
    assert engine.run.await_args.args == (None,)
    assert engine.run.await_args.kwargs["usage_limits"].request_limit == 6
    assert engine.run.await_args.kwargs["deferred_tool_results"].calls == {
        "question": "yes"
    }


async def test_resume_requires_exactly_the_pending_batch_before_any_agent_run(app):
    service, turn = await admitted_turn(app)
    engine = Mock(spec=Agent)
    batch = DeferredToolRequests(
        calls=[
            ToolCallPart("ask_user_question", {}, "question"),
            ToolCallPart("wait_for_tasks", {}, "wait"),
        ]
    )
    saved = Conversation(deferred_tool_requests=batch)
    answers = {"question": "yes", "wait": {"done": True}}
    for bad in (None, {}, {"wait": {}}, {**answers, "other": "extra"}):
        with pytest.raises(ValueError):
            await agent.run(engine, service, turn, saved, bad)
    with pytest.raises(ValueError):
        await agent.run(engine, service, turn, Conversation(), answers)
    batch.approvals.append(ToolCallPart("write", {}, "unapproved"))
    with pytest.raises(ValueError):
        await agent.run(engine, service, turn, saved, answers)
    engine.run.assert_not_awaited()


async def test_replay_rebuilds_local_tools_without_freezing_services_or_secrets(
    app, monkeypatch
):
    service, turn = await admitted_turn(app)
    remote = {
        "name": "mcp__stock__count",
        "deferred": True,
        "description": "Check stock",
        "schema": {"type": "object", "properties": {}},
        "connection": "stock",
        "remote": "count",
    }
    mock_load = AsyncMock(return_value=Conversation(new_message_index=0))
    monkeypatch.setattr(history, "load", mock_load)
    profiles = AsyncMock(return_value=[{"key": "sensitive-http-header"}])
    monkeypatch.setattr(remote_tools, "profiles", profiles)

    async def discover(connections, settings):
        assert not profiles.await_args.args[0].in_transaction()
        assert connections == profiles.return_value
        return [remote], ["unavailable"]

    monkeypatch.setattr(remote_tools, "discover", discover)
    prepared, packed = await prepare_input(service, turn.token, resuming=False)
    assert "unavailable" in prepared.instructions
    assert history.unpack(packed) == mock_load.return_value
    assert prepared.external == (remote,)
    recorded = pickle.dumps(prepared)
    assert b"sensitive-http-header" not in recorded
    assert b"fixture" not in recorded
    assert b"additionalProperties" not in recorded
    assert b"mcp__stock__count" in recorded

    restored = pickle.loads(recorded)
    deps = RunDeps(service, restored)
    ctx = RunContext(deps=deps, model=StubModel(), usage=RunUsage())
    available = await tools.available(ctx).get_tools(ctx)
    assert {"find_skill", "wait_for_tasks", "run_command"}.isdisjoint(available)
    assert available[remote["name"]].tool_def.defer_loading
    assert available[remote["name"]].tool_def.parameters_json_schema == remote["schema"]
    assert set(available) == {
        t.name for t in tools.functions("basic", turn.builtin)
    } | {remote["name"]}
    with pytest.raises(TypeError, match="dependencies"):
        pickle.dumps(deps)


def test_operation_id_is_stable_on_replay_and_distinct_across_model_steps():
    assert identity({"b": 2, "a": 1}) == identity({"a": 1, "b": 2})
    assert (
        len(
            {
                identity(turn, step, call)
                for turn in ["a", "b"]
                for step in range(3)
                for call in ["x", "y"]
            }
        )
        == 12
    )


async def test_model_client_excludes_local_endpoints_from_the_project_proxy():
    import asyncio

    from orchmesh.config import Settings

    visited = []

    async def handle(reader, writer):
        visited.append(await reader.readline())
        writer.write(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    # A real local model endpoint must not send its request through the proxy.
    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        settings = Settings(_env_file=None, http_proxy="http://127.0.0.1:1")
        async with http_client(settings) as client:
            assert (await client.get(f"http://127.0.0.1:{port}/v1")).status_code == 204
        assert len(visited) == 1


async def test_new_task_resets_only_cost_and_resuming_cannot_refill_it(monkeypatch):
    task = SimpleNamespace(
        session_id="own",
        owner_id="account",
        inputs=SimpleNamespace(start_after_entry="anchor"),
    )
    saved = Conversation(
        messages=[ModelRequest.user_text_prompt("keep")], usage=RunUsage(requests=49)
    )
    store = SimpleNamespace(load=AsyncMock(return_value=saved))
    monkeypatch.setattr(history, "store", AsyncMock(return_value=store))
    loaded = await history.load(None, task, resuming=False)
    assert loaded.usage.requests == 0 and loaded.messages[0].parts[0].content == "keep"
    saved.usage.requests = 10
    saved.deferred_tool_requests = object()
    assert (await history.load(None, task, resuming=True)).usage.requests == 10


async def test_replayed_turn_appends_only_new_messages_and_keeps_the_store_revision(
    monkeypatch,
):
    from pydantic_ai.messages import (
        ModelResponse,
        TextPart,
        ToolReturnPart,
    )

    call = ToolCallPart("question", {"which": "one"}, "c1")
    prior = [
        ModelRequest.user_text_prompt("inherited"),
        ModelResponse([TextPart("answer")]),
    ]
    first = [ModelRequest.user_text_prompt("this task"), ModelResponse([call])]
    paused = Conversation(
        conversation_id="chat",
        revision="on-disk",
        usage=RunUsage(requests=1),
        messages=prior + first,
        new_message_index=4,
        deferred_tool_requests=DeferredToolRequests(
            calls=[call], metadata={"c1": {"ref": "abc"}}
        ),
    )
    paused.messages[-1].metadata = {"start": 3}
    replay = history.unpack(history.pack(paused))
    assert replay == paused and replay.new_message_index == 4
    additions = [
        ModelRequest(parts=[ToolReturnPart("question", "answered", "c1")]),
        ModelResponse([TextPart("done")]),
    ]
    replay.messages.extend(additions)
    replay.deferred_tool_requests = None
    replay.usage.requests += 1
    task_only = history.window(replay, len(prior))
    assert task_only.messages == first + additions and task_only.new_message_index == 2
    assert len(replay.messages) == 6 and replay.new_message_index == 4
    with pytest.raises(ValueError):
        history.window(replay, 5)
    log = SimpleNamespace(save=AsyncMock(return_value=[SimpleNamespace(id="latest")]))
    monkeypatch.setattr(history, "store", AsyncMock(return_value=log))
    task = SimpleNamespace(session_id="chat", owner_id="owner")
    assert (await history.save(None, task, task_only))["head"] == "latest"
    delta = log.save.await_args.args[0]
    assert delta.revision == "on-disk" and delta.usage.requests == 2
    assert delta.messages == additions and delta.new_message_index == 0
    assert log.save.await_args.kwargs["scope"] == "owner"
    task_only.new_message_index = None
    with pytest.raises(ValueError):
        await history.save(None, task, task_only)
    log.save.assert_awaited_once()


async def test_approved_call_can_pause_again_without_an_extra_message(monkeypatch):
    from pydantic_ai.conversation_store import InMemoryConversationStore
    from pydantic_ai.messages import ModelResponse, UserPromptPart

    log = InMemoryConversationStore()
    monkeypatch.setattr(history, "store", AsyncMock(return_value=log))
    task = SimpleNamespace(session_id="chat", owner_id="owner")
    call = ToolCallPart("mcp__books__review", {"order": "A"}, "c1")
    messages = [ModelRequest([UserPromptPart("review")]), ModelResponse([call])]
    approval = DeferredToolRequests(approvals=[call])
    conversation = Conversation(
        conversation_id="chat",
        messages=messages,
        new_message_index=0,
        deferred_tool_requests=approval,
    )
    cursor = await history.save(None, task, conversation)
    waiting = await history.load(None, task, resuming=True)
    assert waiting.deferred_tool_requests == approval
    review = DeferredToolRequests(
        calls=[call], metadata={"c1": {"operation_id": "original"}}
    )
    waiting.deferred_tool_requests = review
    await history.save(None, task, history.unpack(history.pack(waiting)))
    restored = await history.load(None, task, resuming=True)
    assert restored.deferred_tool_requests == review
    assert restored.revision != waiting.revision
    assert restored.messages == messages
    assert (await log.read_record("chat")).head_id == cursor["head"]

    # Empty final answers must still fail; a paused save is not a delivery.
    restored.deferred_tool_requests = None
    with pytest.raises(ValueError, match="No conversation entries"):
        await history.save(None, task, restored)
