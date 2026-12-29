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
from orchmesh.storage import Artifact, Conversation, Task, now_utc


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


async def test_chat_only_projects_matching_uploads_in_scope(app):
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid, other = [
            (await client.post("/api/conversations")).json()["id"] for _ in range(2)
        ]
        async with app.state.db.sessions.begin() as session:

            def file(key, user=owner, conversation=cid, task="input"):
                row = Artifact(
                    id=key,
                    owner_id=user,
                    conversation_id=conversation,
                    task_id=task,
                    name=f"{key}.csv",
                    path="/private",
                    size=1,
                    digest="verified",
                )
                session.add(row)
                return row.grant

            grants = [
                file("original"),
                file("foreign", user=uuid.uuid4()),
                file("elsewhere", conversation=other),
                file("delivery", task="previous"),
                {**file("changed"), "digest": "old"},
            ]
            session.add(task_row(owner, cid, grants=grants))
        (message,) = (await client.get(f"/api/conversations/{cid}")).json()["messages"]
        assert [f["id"] for f in message["uploads"]] == ["original"]
        assert "/private" not in str(message)


async def test_chat_live_sse_and_completed_snapshot_keep_actual_task_origin(
    app, monkeypatch
):
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        live = [{**reply("live partial"), "task_id": "untrusted-origin"}]
        original = deepcopy(live)
        upload = await client.post(
            f"/api/conversations/{cid}/inputs",
            files={"file": ("stock.csv", b"sku,count")},
        )
        file_id = upload.json()["id"]
        async with app.state.db.sessions.begin() as session:
            artifact = await session.get(Artifact, file_id)
            current = task_row(
                owner, cid, tid="live-task", outcome=None, grants=[artifact.grant]
            )
            session.add(current)
        app.state.manager.live["live-task"] = live
        snapshot = (await client.get(f"/api/conversations/{cid}")).json()
        user, message = snapshot["messages"]
        assert user["request_id"] == "live-task"
        assert user["id"] == "live-task:user" and user["role"] == "user"
        assert message["task_id"] == "live-task" and message["status"] == "running"
        assert message["content"] == live[0]["content"]
        assert "untrusted-origin" not in str(snapshot)
        assert [f["id"] for f in user["uploads"]] == [file_id]

        # Advance the preview after the initial snapshot, then end this HTTP stream.
        async def advance(token):
            if app.state.manager.live["live-task"] is not live:
                return False
            app.state.manager.live["live-task"] = [reply("more text")]
            return True

        monkeypatch.setattr(app.state.auth, "valid_token", advance)
        stream = await client.get(f"/api/conversations/{cid}/events")
        assert stream.status_code == 200
        updates = [
            json.loads(line.removeprefix("data: "))
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ]
        assert updates[0] == {"type": "snapshot", **snapshot}
        assert updates[1]["type"] == "task"
        assert updates[1]["messages"][0] == user
        assert updates[1]["messages"][1]["content"] == reply("more text")["content"]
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
        assert completed["messages"][0] == user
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


async def test_stopped_question_survives_later_turn_and_fork_without_a_reply(app):
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        at = now_utc()
        async with app.state.db.sessions.begin() as session:
            session.add_all(
                [
                    task_row(
                        owner, cid, prompt="核对", created=at, outcome="cancelled"
                    ),
                    task_row(
                        owner, cid, prompt="核对", created=at + timedelta(seconds=1)
                    ),
                ]
            )
        url = f"/api/conversations/{cid}"
        state = (await client.get(url)).json()
        assert state["status"] == "succeeded"
        assert [m["stopped"] for m in state["messages"]] == [True, False]
        branch = (await client.post(url + "/fork")).json()["id"]
        copied = (await client.get(f"/api/conversations/{branch}")).json()["messages"]
        assert [m["stopped"] for m in copied] == [True, False]
        assert all(m["task_id"] is None for m in copied)


def test_fork_keeps_the_status_of_each_consecutive_assistant_bubble():
    from orchmesh.platform.chat import archived_messages

    messages = archived_messages(
        [
            {"role": "user", "content": "核价"},
            {**reply("已安排"), "status": "succeeded"},
            {**reply("汇总未完成"), "status": "failed"},
            {**reply("第二份回报"), "status": "succeeded"},
        ]
    )
    assert [m.status for m in messages if m.role == "assistant"] == [
        "succeeded",
        "failed",
        "succeeded",
    ]


def test_older_fork_requires_evidence_of_a_stopped_turn():
    from orchmesh.platform.chat import archived_messages

    messages = archived_messages(
        [
            {"role": "user", "content": "没有回复"},
            {"role": "user", "content": "部分回复"},
            {**reply("已写出一行"), "status": "cancelled"},
            {"role": "user", "content": "新问题"},
        ]
    )
    assert [m.stopped for m in messages if m.role == "user"] == [False, True, False]


async def test_live_stop_updates_the_question_without_losing_uploads(app, monkeypatch):
    from orchmesh.platform.lifecycle import confirm_stop

    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        url = f"/api/conversations/{cid}"
        upload = await client.post(
            url + "/inputs", files={"file": ("stock.csv", b"sku,count")}
        )
        async with app.state.db.sessions.begin() as session:
            artifact = await session.get(Artifact, upload.json()["id"])
            task = task_row(owner, cid, outcome=None, grants=[artifact.grant])
            task.stop_requested_at = now_utc()
            session.add(task)
            tid = task.id

        async def settle_after_initial_frame(token):
            async with app.state.db.sessions.begin() as session:
                await confirm_stop(session, app.state.manager, tid)
            return True

        monkeypatch.setattr(app.state.auth, "valid_token", settle_after_initial_frame)
        stream = await client.get(url + "/events")
        initial, final = [
            json.loads(line.removeprefix("data: "))
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ]
        assert initial["status"] == "cancelling" and final["status"] == "cancelled"
        (question,) = initial["messages"]
        assert not question["stopped"] and question["uploads"]
        assert final["messages"] == [{**question, "stopped": True}]
        assert final["messages"] == (await client.get(url)).json()["messages"]
