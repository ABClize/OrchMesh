"""Observe the official Pydantic AI request boundary without storing credentials."""

import uuid
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

from conftest import authenticated
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolReturnPart,
)
from scenarios import configure, start, task_row

from orchmesh.platform import transcript
from orchmesh.platform.agent import InspectRequest, prepare
from orchmesh.storage import Memory, Preference, Task


async def test_tool_names_do_not_change_model_input_or_reveal_credentials():
    req = ModelRequest.user_text_prompt("text", instructions="instruction")
    req.metadata = {"other": "value"}
    ctx = SimpleNamespace(messages=[req])
    spec = SimpleNamespace(name="lookup", secret="private")
    params = SimpleNamespace(declared_function_tools=[spec])
    value = SimpleNamespace(model_request_parameters=params)
    assert await InspectRequest().before_model_request(ctx, value) is value
    assert req.metadata == {"other": "value", "orchmesh_tools": ["lookup"]}
    assert req.instructions == "instruction" and req.parts[0].content == "text"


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
    store.load.return_value = SimpleNamespace(messages=[prior, answer])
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
        assert "my-style" in prepared.instructions
        assert "reference" in prepared.prompt and prepared.prompt.endswith("do work")
        assert not any(
            v in str(prepared)
            for v in ("foreign", "other-owner", "retired-memory", "fixture")
        )
        async with service.db.sessions.begin() as session:
            session.add(Preference(owner_id=owner, memory_enabled=False))
        refreshed = await read()
        assert "my-style" not in refreshed.instructions
        assert not any(t["name"] == "remember_preference" for t in refreshed.catalog)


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
