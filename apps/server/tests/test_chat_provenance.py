import json
import uuid
from contextlib import aclosing
from copy import deepcopy
from unittest.mock import AsyncMock

from conftest import authenticated

from orchmesh.dsh.messages import Messages
from orchmesh.storage import Conversation, Task


def task(owner, conversation, identifier, start, messages, **kwargs):
    return Task(
        id=identifier,
        owner_id=owner,
        request_id=identifier,
        conversation_id=conversation,
        root_id=identifier,
        session_id="native-session",
        session_start_seq=start,
        created_at="2026-11-03T00:00:00+00:00",
        definition={},
        prompt="same prompt",
        messages=messages,
        status="completed",
        **kwargs,
    )


def reply(text):
    return {"role": "assistant", "content": [{"type": "text", "text": text}]}


async def test_chat_snapshot_provenance_is_owner_scoped_and_display_only(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        other = uuid.UUID((await two.get("/api/me")).json()["id"])
        inherited = [{**reply("inherited"), "task_id": "source-conversation-task"}]
        first = [{**reply("same response"), "task_id": "untrusted-stored-origin"}]
        second = [reply("same response")]
        async with app.state.db.sessions.begin() as session:
            conversation = await session.get(Conversation, cid)
            conversation.legacy_messages = inherited
            session.add_all(
                [
                    task(owner, cid, "a-second", 20, second),
                    task(owner, cid, "z-first", 0, first),
                    task(owner, cid, "child", 0, [reply("child")], parent_id="z-first"),
                    task(other, cid, "foreign", 100, [reply("private")]),
                ]
            )
        response = await one.get(f"/api/conversations/{cid}")
        assert response.status_code == 200
        state = response.json()
        assert state["messages"] == [
            reply("inherited"),
            {**reply("same response"), "task_id": "z-first"},
            {**reply("same response"), "task_id": "a-second"},
        ]
        assert state["run_id"] == "a-second" and state["cursor"] == 3
        assert (await two.get(f"/api/conversations/{cid}")).status_code == 404
        assert (await two.get(f"/api/conversations/{cid}/events")).status_code == 404
        async with app.state.db.sessions() as session:
            assert (await session.get(Conversation, cid)).legacy_messages == inherited
            assert (await session.get(Task, "z-first")).messages == first
            assert (await session.get(Task, "a-second")).messages == second


async def test_chat_live_sse_and_completed_snapshot_keep_actual_task_origin(
    app, monkeypatch
):
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        stored = [reply("previous checkpoint")]
        live = Messages([reply("live partial")])
        original = deepcopy(live.messages)
        async with app.state.db.sessions.begin() as session:
            current = task(owner, cid, "live-task", 0, stored)
            current.status = "running"
            session.add(current)
        app.state.manager.live["live-task"] = live
        snapshot = (await client.get(f"/api/conversations/{cid}")).json()
        assert snapshot["messages"] == [
            {**reply("live partial"), "task_id": "live-task"}
        ]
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
        assert updates[0]["type"] == "snapshot"
        for field in ("messages", "status", "run_id", "cursor"):
            assert updates[0][field] == snapshot[field]
        assert live.messages == original
        async with app.state.db.sessions.begin() as session:
            persisted = await session.get(Task, "live-task")
            assert persisted.messages == stored
            persisted.messages = deepcopy(original)
            persisted.status = "completed"
        app.state.manager.live.pop("live-task")
        completed = (await client.get(f"/api/conversations/{cid}")).json()
        assert completed["messages"] == snapshot["messages"]
        assert completed["status"] == "completed"
