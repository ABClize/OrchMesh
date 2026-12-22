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


@pytest.mark.parametrize(
    "name,args,receipt",
    [
        (
            "edit",
            {"path": "file", "old_text": "private", "new_text": "new"},
            {"error": "INVALID_EDIT"},
        ),
        ("run_command", {"command": "private"}, {"error": "PENDING_OPERATION"}),
        ("mcp__store__buy", {"order": "private"}, {"error": "UNCONFIRMED_OPERATION"}),
    ],
)
def test_rejected_or_unsent_operations_hide_arguments_after_replay(name, args, receipt):
    conversation = Conversation(
        messages=[
            ModelResponse([ToolCallPart(name, args, "once")]),
            ModelRequest([ToolReturnPart(name, receipt, "once")]),
        ]
    )
    restored = history.unpack(history.pack(conversation))
    for source in (conversation, restored):
        view = transcript.project(source.messages)
        assert view[-1]["isError"]
        assert receipt["error"] in str(view)
        assert "private" not in str(view)
        assert "private" in str(source.messages)


def test_executed_command_with_nonzero_exit_retains_arguments():
    args = {"command": "exit 7"}
    view = transcript.project(
        [
            ModelResponse([ToolCallPart("run_command", args, "ran")]),
            ModelRequest([ToolReturnPart("run_command", {"exit_code": 7}, "ran")]),
        ]
    )
    assert view[-1]["isError"]
    assert view[0]["content"][0]["arguments"] == args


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
        assert signal.value.metadata is not None
        raw = ToolCallPart("wait_for_tasks", {"task_ids": ["different"]}, "wait")
        batch = DeferredToolRequests(
            calls=[raw], metadata={"wait": signal.value.metadata}
        )
        decoded = history.unpack(
            history.pack(Conversation(deferred_tool_requests=batch))
        )
        assert decoded.deferred_tool_requests is not None
        (action,) = deferred_actions(decoded.deferred_tool_requests)
        assert action.payload == {"mode": "all", "task_ids": ["child"]}
        with pytest.raises(ValueError):
            deferred_actions(DeferredToolRequests(calls=[raw]))


async def test_deferred_collection_preserves_validated_target_and_page(app):
    from test_task_coordination import series

    from orchmesh.platform.lifecycle import Resume, advance, finish
    from orchmesh.platform.pauses import pause

    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        name = "get_task_result"
        args = {"task_id": child.task_id, "offset": 2, "limit": 3}
        with pytest.raises(CallDeferred) as signal:
            await invoke(service, root, name, args, "read")
        metadata = signal.value.metadata
        assert metadata is not None
        raw = ToolCallPart(name, {"task_id": "different", "offset": 0}, "read")
        batch = DeferredToolRequests(calls=[raw], metadata={"read": metadata})
        restored = history.unpack(
            history.pack(Conversation(deferred_tool_requests=batch))
        )
        assert restored.deferred_tool_requests is not None
        actions = deferred_actions(restored.deferred_tool_requests)
        async with service.db.sessions.begin() as session:
            pid = await pause(session, root, actions)
        async with service.db.sessions.begin() as session:
            await finish(session, service, child, "succeeded", {"summary": "ABCDEFG"})
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, root.task_id, pid)
            assert isinstance(resumed, Resume)
            assert resumed.results["read"]["result"] == "CDE"
            assert resumed.results["read"]["next_offset"] == 5

        # Replaying a plain status wait must never upgrade it to a collection.
        wait = ToolCallPart("wait_for_tasks", {"task_ids": [child.task_id]}, "read")
        with pytest.raises(ValueError):
            deferred_actions(
                DeferredToolRequests(calls=[wait], metadata=batch.metadata)
            )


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
