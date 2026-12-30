"""Observe the official Pydantic AI request boundary without storing credentials."""

import uuid
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from pydantic_ai import Conversation, RunContext
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import RunUsage
from scenarios import configure, start, task_row
from toolkit import toolset

from orchmesh.platform import transcript
from orchmesh.platform.agent import InspectRequest
from orchmesh.platform.coordination import Claim
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.turn import Turn, prepare
from orchmesh.storage import Memory, Preference, Task


def request_context(turn, messages):
    return RunContext(
        deps=RunDeps(Mock(), turn),
        model=StubModel(),
        usage=RunUsage(),
        messages=messages,
    )


async def test_tool_names_do_not_change_model_input_or_reveal_credentials():
    req = ModelRequest.user_text_prompt("text", instructions="instruction")
    req.metadata = {"other": "value"}
    turn = Turn(
        token=Claim.current(task_row(uuid.uuid4(), "chat")),
        model={},
        instructions="instruction",
        prompt="text",
        offset=0,
        timeout=30,
        request_limit=2,
    )
    ctx = request_context(turn, [req])
    spec = ToolDefinition(name="lookup", metadata={"secret": "private"})
    value = ModelRequestContext(
        model=ctx.model,
        model_settings=None,
        messages=[req],
        model_request_parameters=ModelRequestParameters(function_tools=[spec]),
    )
    assert await InspectRequest().prepare_model_request(ctx, value) is value
    assert req.metadata["orchmesh_context"]["retain_short_evidence"] is True
    assert req.metadata["other"] == "value" and req.metadata["orchmesh_tools"] == [
        "lookup"
    ]
    assert (
        req.metadata["orchmesh_context"]["estimated_message_tokens_before_context"] > 0
    )
    assert "private" not in str(req.metadata)
    assert req.instructions == "instruction" and req.parts[0].content == "text"


async def test_prompt_cut_adds_the_replay_window_and_preserves_stream_options():
    req = ModelRequest.user_text_prompt("current")
    messages = [
        ModelRequest.user_text_prompt("past " * 6000),
        ModelResponse([TextPart("previous")]),
        req,
    ]
    turn = Turn(
        token=Claim.current(task_row(uuid.uuid4(), "chat")),
        model={"context_window": 4096},
        instructions="",
        prompt="current",
        offset=2,
        timeout=30,
        request_limit=2,
        history_base=8,
    )
    ctx = request_context(turn, messages)
    value = ModelRequestContext(
        model=ctx.model,
        model_settings=None,
        messages=messages,
        model_request_parameters=ModelRequestParameters(),
        model_id="orchmesh:task",
        streaming=True,
    )
    sent = await InspectRequest().prepare_model_request(ctx, value)
    assert sent.streaming and sent.model_id == value.model_id
    assert sent.messages == [req] and len(messages) == 3
    assert req.metadata["orchmesh_history_from"] == 10


async def test_prompt_needs_current_request_and_excludes_private_reasoning(
    monkeypatch,
):
    task = task_row(uuid.uuid4(), "chat")
    store = SimpleNamespace(load=AsyncMock())
    monkeypatch.setattr(transcript, "store", AsyncMock(return_value=store))
    own = AsyncMock(return_value=[])
    monkeypatch.setattr(transcript, "entries", own)
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    prior = ModelRequest.user_text_prompt("previous")
    answer = ModelResponse(
        [ThinkingPart("hidden"), TextPart("reply")],
        provider_details={"token": "secret"},
    )
    current = ModelRequest.user_text_prompt("current", instructions="now")
    current.metadata = {"orchmesh_tools": ["read"], "credential": "private"}
    store.load.return_value = Conversation(messages=[prior, answer])
    assert await transcript.effective_prompt(session, task) is None
    store.load.return_value.messages.append(current)
    own.return_value = [SimpleNamespace(message=current)]
    captured = await transcript.effective_prompt(session, task)
    assert captured["input"]["tools"] == ["read"]
    assert captured["boundary"] == "pydantic-ai-request"
    assert captured["input"]["system"] == "now"
    assert [row["content"][0]["text"] for row in captured["input"]["messages"]] == [
        "previous",
        "reply",
        "current",
    ]
    assert all(k not in str(captured) for k in ["hidden", "secret", "private"])
    store.load.assert_awaited_with(task.session_id, scope=str(task.owner_id))


async def test_old_prompt_does_not_gain_tool_contents_after_an_upgrade(monkeypatch):
    task = task_row(uuid.uuid4(), "chat")
    messages = [
        ModelRequest([ToolReturnPart("read", f"record-{i}" + "a" * 600, str(i))])
        for i in range(3)
    ]
    root = Conversation(messages=messages)
    store = SimpleNamespace(load=AsyncMock(return_value=root))
    monkeypatch.setattr(transcript, "store", AsyncMock(return_value=store))
    monkeypatch.setattr(
        transcript,
        "entries",
        AsyncMock(return_value=[SimpleNamespace(message=m) for m in messages]),
    )
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    legacy = await transcript.effective_prompt(session, task)
    assert "record-0" not in str(legacy) and "record-1" in str(legacy)
    root.messages[-1].metadata = {"orchmesh_context": {"retain_short_evidence": True}}
    current = await transcript.effective_prompt(session, task)
    assert "record-0" in str(current)


async def test_prompt_has_scoped_enabled_preferences_and_never_reveals_model_secrets(
    app,
):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await service.admit(owner, cid, "do work", "one", quote="reference")
        token = await start(service, tid)
        async with service.db.sessions.begin() as session:
            session.add_all(
                [
                    Memory(owner_id=owner, content="my-style"),
                    Memory(owner_id=owner, agent_id="wrong-agent", content="foreign"),
                    Memory(owner_id=uuid.uuid4(), content="other-owner"),
                    Memory(owner_id=owner, enabled=False, content="retired-memory"),
                ]
            )

        async def read():
            async with service.db.sessions() as session:
                return await prepare(session, await session.get(Task, tid), token)

        prepared = await read()
        from orchmesh.platform.context_model import ContextModel

        async def sent(turn, *, after_load=False):
            params = ModelRequestParameters()
            model = ContextModel(StubModel(), RunDeps(service, turn))
            original = [ModelRequest.user_text_prompt(turn.prompt)]
            if after_load:
                # Capability loading can prepend a framework note to the prompt
                # and append user-channel instructions to the tool result.
                original[0].parts.insert(0, SystemPromptPart("framework note"))
                original.append(
                    ModelRequest(
                        parts=[
                            ToolReturnPart("load_capability", "ok", "team"),
                            UserPromptPart("tool instructions"),
                        ]
                    )
                )
            view = await model._messages(original, None, params)
            assert "my-style" not in str(original)
            if after_load:
                assert "my-style" not in str(view[-1])
                assert "framework note" in str(view[0])
            return str(view)

        assert "my-style" not in str(prepared)
        assert "my-style" in await sent(prepared)
        assert "my-style" in await sent(prepared, after_load=True)
        visible = await sent(prepared)
        assert "orchmesh.preferences" in visible
        assert not any(
            v in visible for v in ("foreign", "other-owner", "retired-memory")
        )
        assert "reference" in prepared.prompt and prepared.prompt.endswith("do work")
        assert not any(
            v in str(prepared)
            for v in ("foreign", "other-owner", "retired-memory", "fixture")
        )
        async with service.db.sessions.begin() as session:
            session.add(Preference(owner_id=owner, memory_enabled=False))
        refreshed = await read()
        assert "my-style" not in str(refreshed)
        assert "my-style" not in await sent(prepared)
        assert "my-style" not in await sent(prepared, after_load=True)
        assert "remember_preference" not in toolset(refreshed).tools


async def test_only_successful_publication_reveals_downloads(monkeypatch):
    task = task_row(uuid.uuid4(), "chat")
    data = {"kind": "orchmesh.files.v1", "files": [{"path": "@artifacts/id/report"}]}
    request = ModelRequest(parts=[ToolReturnPart("present", data, "effect")])
    monkeypatch.setattr(
        transcript,
        "entries",
        AsyncMock(return_value=[SimpleNamespace(message=request)]),
    )
    task.outcome = None
    pending = await transcript.display(None, task)
    assert "orchmesh.pending.v1" in str(pending)
    assert "@artifacts" not in str(pending)
    task.outcome = "failed"
    failed = await transcript.display(None, task)
    assert failed[0]["isError"] and "@artifacts" not in str(failed)
    task.outcome = "succeeded"
    assert "@artifacts/id/report" in str(await transcript.display(None, task))
    assert data["files"][0]["path"] == "@artifacts/id/report"


async def test_fetch_only_task_suffix_using_authorized_store_windows(monkeypatch):
    task = task_row(uuid.uuid4(), "chat")
    task.inputs.start_after_entry = "499"
    task.started_at = task.created_at
    log = [SimpleNamespace(id=str(i), parent_id=str(i - 1)) for i in range(524)]
    limits = []

    async def fetch(session_id, *, scope, limit=None):
        assert scope == str(task.owner_id)
        assert session_id == task.session_id
        limits.append(limit)
        return log[-limit:] if limit else log

    store = SimpleNamespace(load_entries=fetch)
    monkeypatch.setattr(transcript, "store", AsyncMock(return_value=store))
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    assert await transcript.entries(session, task) == log[500:]
    assert all(limit and limit <= 64 for limit in limits)
    assert len(limits) <= 3
    task.inputs.start_after_entry = "unknown"
    with pytest.raises(ValueError):
        await transcript.entries(session, task)


def test_request_window_keeps_whole_turns_and_never_drops_current_tools():
    from pydantic_ai.messages import ToolCallPart

    from orchmesh.platform.context import InputTooLarge, fit_history

    schema = {"context_window": 4096, "max_output_tokens": 1024}
    old = [
        ModelRequest.user_text_prompt("very old " * 2500),
        ModelResponse([TextPart("old")]),
    ]
    pair = [
        ModelRequest.user_text_prompt("verify"),
        ModelResponse([ToolCallPart("read", {"path": "f"}, "id")]),
        ModelRequest(parts=[ToolReturnPart("read", "ok", "id")]),
        ModelResponse([TextPart("done")]),
    ]
    recent = [ModelRequest.user_text_prompt("next", instructions="follow instructions")]
    history = old + pair + recent
    assert fit_history(schema, history, [], 6) == 2
    assert fit_history(schema, history[2:], [], 4) == 0
    pair[2].parts[0].content = "large output " * 2500
    assert fit_history(schema, history, [], 6) == 6
    with pytest.raises(InputTooLarge):
        fit_history(schema, history, [], 2)
    huge = SimpleNamespace(
        name="remote", description="many words " * 3000, parameters_json_schema={}
    )
    with pytest.raises(InputTooLarge):
        fit_history(schema, recent, [huge], 0)
    assert len(history) == 7 and history[0].parts[0].content.startswith("very old")


async def test_untrusted_material_sent_only_in_request_user_data(app):
    from pydantic_ai import Agent
    from pydantic_ai.models.function import FunctionModel

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await service.admit(owner, cid, "real request", "one")
        token = await start(service, tid)
        async with service.db.sessions() as session:
            task = await session.get(Task, tid)
            task.inputs.execution_spec["definition"]["skills"] = [
                {
                    "id": "draft",
                    "name": "custom",
                    "kind": "draft",
                    "description": "untrusted-skill",
                    "revision": "draft",
                }
            ]
            task.inputs.execution_spec["grants"] = [
                {"id": "upload", "name": "untrusted-file"}
            ]
            turn = await prepare(session, task, token)

    async def model(messages, info):
        assert messages[-1].parts[0].content.endswith("real request")
        for item in ("untrusted-skill", "untrusted-file"):
            assert item not in info.instructions
            assert item in messages[-1].parts[0].content
        return ModelResponse([TextPart("ok")])

    runtime = Agent(
        FunctionModel(model), deps_type=RunDeps, capabilities=[InspectRequest()]
    )
    result = await runtime.run(
        turn.prompt, deps=RunDeps(service, turn), instructions=turn.instructions
    )
    assert "untrusted-" not in str(result.conversation.messages)
