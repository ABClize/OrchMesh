"""Runtime policy at the actual agent, model and operation seams."""

from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from conftest import authenticated
from scenarios import admit, configure, start
from test_models import profiles

from orchmesh.models import http_client, resolve_provider
from orchmesh.platform import agent, runtime
from orchmesh.platform.operations import identity
from orchmesh.storage import Task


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


async def test_changed_model_endpoint_cannot_take_over_an_admitted_request(
    app, monkeypatch
):
    service = configure(app)
    monkeypatch.setattr(runtime, "_service", service)
    model = service.settings.models[0]
    ctx = SimpleNamespace(deps=SimpleNamespace(model=model.snapshot("default")))
    service.settings.models = [
        model.model_copy(update={"base_url": "https://other.invalid"})
    ]
    with pytest.raises(ValueError, match="changed"):
        agent.resolve(ctx, "orchmesh:unit")
    with pytest.raises(ValueError, match="Unexpected"):
        agent.resolve(ctx, "orchmesh:other")


async def test_deadline_is_frozen_and_resuming_does_not_repeat_the_prompt(
    app,
):
    service = configure(app)
    service.settings.run_timeout = 42
    service.settings.task_request_limit = 6
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(service, client)
        token = await start(service, tid)
        async with service.db.sessions() as session:
            turn = await agent.prepare(session, await session.get(Task, tid), token)
    engine = SimpleNamespace(run=AsyncMock())
    await agent.run(engine, turn, None, None)
    assert engine.run.await_args.kwargs["timeout"] == 42
    assert engine.run.await_args.args == (turn.prompt,)
    service.settings.run_timeout = 120
    service.settings.task_request_limit = 19
    await agent.run(engine, turn, None, {"question": "yes"})
    assert engine.run.await_args.kwargs["timeout"] == 42
    assert engine.run.await_args.args == (None,)
    assert engine.run.await_args.kwargs["usage_limits"].request_limit == 6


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
    from pydantic_ai import Conversation
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.usage import RunUsage

    from orchmesh.platform import history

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
    from pydantic_ai import Conversation, DeferredToolRequests
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
    )
    from pydantic_ai.usage import RunUsage

    from orchmesh.platform import history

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
