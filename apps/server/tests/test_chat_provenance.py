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
        assert state["messages"][0] == reply("inherited")
        assert [m["task_id"] for m in state["messages"][1:]] == ["z-first", "a-second"]
        assert "private" not in str(state)
        assert state["run_id"] == "a-second" and state["cursor"] == 3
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
