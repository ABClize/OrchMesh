"""Contracts at the Pydantic AI call, pause and public transcript boundaries."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from pydantic import ValidationError
from pydantic_ai import CallDeferred, Conversation, DeferredToolRequests
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from scenarios import admit, configure, start
from toolkit import invoke

from orchmesh.platform import history, transcript
from orchmesh.platform.pauses import deferred_actions


@pytest.mark.parametrize("outcome", ["retried", "failed"])
def test_public_errors_do_not_reveal_rejected_arguments(outcome):
    call = ToolCallPart("find_skill", {"private-key": "private-value"}, "c")
    reply = ToolReturnPart("find_skill", "check the fields", "c", outcome=outcome)
    messages = [ModelResponse([call]), ModelRequest([reply])]
    view = transcript.project(messages)
    assert view[-1]["isError"]
    assert "private" not in str(view)
    assert "private-value" in str(call.args)  # never rewrite the stored conversation


async def test_wait_uses_only_the_validated_arguments_after_durable_roundtrip(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        for args in (
            {"request": {"task_ids": ["child"]}},
            {"task_ids": []},
            {"task_ids": ["a"] * 129},
            {"task_ids": ["a"], "mode": "typo"},
        ):
            with pytest.raises(ValidationError):
                await invoke(manager, token, "wait_for_tasks", args)
        with pytest.raises(CallDeferred) as signal:
            await invoke(manager, token, "wait_for_tasks", {"task_ids": ["child"]})
        raw = ToolCallPart("wait_for_tasks", {"task_ids": ["different"]}, "wait")
        batch = DeferredToolRequests(
            calls=[raw], metadata={"wait": signal.value.metadata}
        )
        decoded = history.unpack(
            history.pack(Conversation(deferred_tool_requests=batch))
        )
        (action,) = deferred_actions(decoded.deferred_tool_requests)
        assert action.payload == {"mode": "all", "task_ids": ["child"]}
        with pytest.raises(ValueError):
            deferred_actions(DeferredToolRequests(calls=[raw]))


def test_unknown_effect_keeps_its_history_prefix_when_acknowledged():
    call = ToolCallPart("run_command", {"command": "private"}, "once")
    paused = ModelResponse([call])
    acknowledged = ModelRequest(
        [ToolReturnPart("run_command", {"unknown": True}, "once")]
    )
    before = transcript.project([paused])
    after = transcript.project([paused, acknowledged])
    assert before == after[:1]
    assert "private" not in str(after)
    assert after[-1]["isError"]


async def test_memory_receipt_cannot_bypass_revocation(app):
    from orchmesh.platform.tool_errors import PlatformToolError
    from orchmesh.storage import Preference

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        args = {"content": "Use short answers."}
        receipt = await invoke(manager, token, "remember_preference", args)
        assert receipt["status"] == "saved"
        assert await invoke(manager, token, "remember_preference", args) == receipt
        async with manager.db.sessions.begin() as session:
            await session.merge(Preference(owner_id=owner, memory_enabled=False))
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(manager, token, "remember_preference", args)
