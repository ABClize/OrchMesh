import json
import uuid
from contextlib import aclosing
from copy import deepcopy
from datetime import timedelta
from unittest.mock import AsyncMock

from conftest import authenticated
from scenarios import task_row

from orchmesh.platform.coordination import Claim
from orchmesh.platform.lifecycle import finish
from orchmesh.storage import Conversation, Task, now_utc


def reply(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


async def test_chat_snapshot_provenance_is_owner_scoped_and_display_only(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        other = uuid.UUID((await two.get("/api/me")).json()["id"])
        inherited = [{**reply("inherited"), "task_id": "source-conversation-task"}]
        at = now_utc()
        async with app.state.db.sessions.begin() as session:
            conversation = await session.get(Conversation, cid)
            conversation.legacy_messages = inherited
            session.add_all(
                [
                    task_row(
                        owner, cid, tid="a-second", created=at + timedelta(seconds=1)
                    ),
                    task_row(owner, cid, tid="z-first", created=at),
                    task_row(owner, cid, tid="child", root="z-first", parent="z-first"),
                    task_row(other, cid, tid="foreign", prompt="private"),
                ]
            )
        response = await one.get(f"/api/conversations/{cid}")
        assert response.status_code == 200
        state = response.json()
        assert state["messages"][0]["task_id"] is None
        assert state["messages"][0]["content"] == reply("inherited")["content"]
        assert "source-conversation-task" not in str(state)
        assert [m["task_id"] for m in state["messages"][1:]] == ["z-first", "a-second"]
        assert "private" not in str(state)
        assert state["task_id"] == "a-second" and len(state["messages"]) == 3
        assert (await two.get(f"/api/conversations/{cid}")).status_code == 404
        assert (await two.get(f"/api/conversations/{cid}/events")).status_code == 404
        async with app.state.db.sessions() as session:
            assert (await session.get(Conversation, cid)).legacy_messages == inherited


async def test_chat_live_sse_and_completed_snapshot_keep_actual_task_origin(
    app, monkeypatch
):
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        live = [{**reply("live partial"), "task_id": "untrusted-origin"}]
        original = deepcopy(live)
        async with app.state.db.sessions.begin() as session:
            current = task_row(owner, cid, tid="live-task", outcome=None)
            session.add(current)
        app.state.manager.live["live-task"] = live
        snapshot = (await client.get(f"/api/conversations/{cid}")).json()
        user, message = snapshot["messages"]
        assert user["request_id"] == "live-task"
        assert user["id"] == "live-task:user" and user["role"] == "user"
        assert message["task_id"] == "live-task" and message["status"] == "running"
        assert message["content"] == live[0]["content"]
        assert "untrusted-origin" not in str(snapshot)
        # End this finite HTTP stream after its first live snapshot, while still
        # exercising the real SSE display boundary and normal bearer dependency.
        monkeypatch.setattr(
            app.state.auth, "valid_token", AsyncMock(side_effect=[True, False])
        )
        stream = await client.get(f"/api/conversations/{cid}/events")
        assert stream.status_code == 200
        updates = [
            json.loads(line.removeprefix("data: "))
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ]
        assert updates[0] == {"type": "snapshot", **snapshot}
        assert live == original
        async with app.state.db.sessions.begin() as session:
            persisted = await session.get(Task, "live-task")
            await finish(
                session,
                app.state.manager,
                Claim.current(persisted),
                "succeeded",
                {"summary": "final"},
            )
        # A delayed stream frame cannot supersede a committed result.
        completed = (await client.get(f"/api/conversations/{cid}")).json()
        assert completed["messages"][0]["task_id"] == "live-task"
        assert "live partial" not in str(completed)
        assert completed["status"] == "succeeded"


async def test_chat_pairs_calls_in_order_and_never_attributes_tool_context_to_the_user(
    monkeypatch,
):
    from types import SimpleNamespace

    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        SystemPromptPart,
        TextPart,
        ThinkingPart,
        ToolCallPart,
        ToolReturnPart,
        UserPromptPart,
    )

    from orchmesh.platform import transcript
    from orchmesh.platform.chat import archived_messages, task_messages

    task = task_row(uuid.uuid4(), "chat", tid="native", outcome=None, prompt="verify")
    task.inputs.request_body["quote"] = "original\n> quoted"
    raw = [
        ModelRequest([SystemPromptPart("internal"), UserPromptPart("augmented")]),
        ModelResponse([ThinkingPart("hidden"), ToolCallPart("read", {"p": 1}, "c")]),
        ModelRequest(
            [ToolReturnPart("read", "first", "c"), UserPromptPart("tool data")]
        ),
        ModelResponse([ToolCallPart("read", {"p": "private"}, "c")]),
        ModelRequest([ToolReturnPart("read", {"error": "denied"}, "c")]),
        ModelResponse([TextPart("done")]),
    ]
    live = {task.id: transcript.public_steps(raw)}
    before = deepcopy(live)
    preview = await task_messages(None, task, live)
    user, reply = [m.model_dump() for m in preview]
    assert user["content"] == "verify" and user["quote"] == "original\n> quoted"
    assert user["request_id"] == task.request_key
    first, second, text = reply["content"]
    assert first["result"] == "first" and first["args"] == {"p": 1}
    assert second["args"] == {} and second["isError"] and "denied" in second["result"]
    assert text == {"type": "text", "text": "done"}
    for secret in ("internal", "augmented", "hidden", "private", "tool data"):
        assert secret not in str(preview)

    # Reading the timeline cannot mutate the live tool parts or their receipts.
    assert (await transcript.display(None, task, live))[1]["content"][0]["id"] == "c"
    assert live == before
    task.outcome = "succeeded"
    monkeypatch.setattr(
        transcript,
        "entries",
        AsyncMock(return_value=[SimpleNamespace(message=m) for m in raw]),
    )
    saved = await task_messages(None, task, live)
    assert [m.model_dump() for m in saved] == [user, {**reply, "status": "succeeded"}]
    frozen = archived_messages([user, reply])
    assert all(m.task_id is None for m in frozen)
    assert frozen[0].model_dump()["request_id"] is None
    assert frozen[1].content == saved[1].content


def test_imported_calls_never_consume_another_turns_receipt():
    from orchmesh.platform.chat import archived_messages

    call = {"type": "toolCall", "id": "same", "name": "run_command", "arguments": {}}
    rows = [
        {
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "check"}, call],
        },
        {"role": "user", "content": "next", "request_id": "foreign"},
        {"role": "toolResult", "toolCallId": "same", "content": "orphan"},
        {"role": "assistant", "content": [call]},
        {"role": "toolResult", "toolCallId": "same", "content": "here"},
        reply("complete"),
    ]
    first, user, last = [m.model_dump() for m in archived_messages(rows)]
    assert first["content"][0] == {"type": "reasoning", "text": "check"}
    assert "result" not in first["content"][1]
    assert user["request_id"] is None
    assert last["content"][0]["result"] == "here"
    assert last["content"][1]["text"] == "complete"
