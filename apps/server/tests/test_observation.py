import asyncio
import json
import uuid
from contextlib import aclosing

import httpx
import pytest
from conftest import authenticated
from scenarios import seed, task_row

from orchmesh.platform.observation import public_event
from orchmesh.storage import Task, User, now_utc


async def test_graph_detail_ownership_and_stream_validation(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid, root, child = await seed(app, one)
        graph = (await one.get(f"/api/conversations/{cid}/graph")).json()
        assert len(graph["nodes"]) == 1
        assert graph["nodes"][0]["call_count"] == 2
        assert {e["kind"] for e in graph["edges"]} == {"call"}
        assert graph["edges"][0]["source"] == "agent:shared-agent"
        assert graph["edges"][0]["target"] == "agent:shared-agent"
        assert graph["edges"][0]["task_ids"] == [child]
        assert (await one.get(f"/api/tasks/{root}")).json()["waiting_for"] == []
        for path in (
            f"/tasks/{child}",
            f"/tasks/{child}/history",
            f"/tasks/{child}/events",
            f"/conversations/{cid}/graph",
            f"/conversations/{cid}/graph/events",
        ):
            assert (await two.get("/api" + path)).status_code == 404
        response = await one.get(
            f"/api/tasks/{child}/events", headers={"Last-Event-ID": f"{root}:2"}
        )
        assert response.status_code == 422
        assert (
            await one.get(f"/api/tasks/{child}/history?after=-2")
        ).status_code == 422
        stream = await one.get(f"/api/tasks/{child}/events")
        assert "event: snapshot" in stream.text and "event: done" in stream.text


async def subscribe(app, client, path, first_event, change):
    """Run the other window's action after receiving the first snapshot."""

    async def observe(scope, receive, send):
        changed = False

        async def mutate(message):
            nonlocal changed
            await send(message)
            if first_event in message.get("body", b"") and not changed:
                changed = True
                await change()

        await app(scope, receive, mutate)

    async with (
        asyncio.timeout(5),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=observe),
            base_url=client.base_url,
            headers=client.headers,
        ) as tab,
    ):
        return await tab.get(path + "/events")


async def test_graph_ends_cleanly_when_deleted_from_another_window(app):
    async with aclosing(await authenticated(app)) as owner:
        cid, _, _ = await seed(app, owner)
        path = f"/api/conversations/{cid}"
        (await owner.patch(path, json={"archived": True})).raise_for_status()

        async def remove():
            (await owner.delete(path)).raise_for_status()

        stream = await subscribe(app, owner, path + "/graph", b"event: graph", remove)
        assert stream.text.count("event: graph") == 1
        assert "event: unavailable" in stream.text
        assert (await owner.get(path + "/graph/events")).status_code == 404


async def test_live_preview_never_advances_the_durable_history_cursor(app):
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with app.state.db.sessions.begin() as session:
            session.add(task_row(owner, cid, tid="preview", outcome=None))
        app.state.manager.live["preview"] = [
            {"role": "assistant", "content": [{"type": "text", "text": "draft"}]}
        ]

        async def finish():
            async with app.state.db.sessions.begin() as session:
                task = await session.get(Task, "preview")
                task.finished_at = now_utc()
                task.outcome = "succeeded"
                task.resolution = {"summary": "final"}

        path = "/api/tasks/preview"
        stream = await subscribe(app, client, path, b"event: snapshot", finish)
        snapshot, first, final, last, done = [
            json.loads(line[5:])
            for line in stream.text.splitlines()
            if line.startswith("data:")
        ]
        assert snapshot["messages"][0]["content"][0]["text"] == "draft"
        assert final["result"] == "final"
        history = (await client.get(path + "/history")).json()
        assert first["events"] + last["events"] == history["events"]
        assert done == {"after": history["next_after"]}
        resumed = await client.get(
            path + "/events",
            headers={"Last-Event-ID": f"preview:{first['next_after']}"},
        )
        assert "draft" not in resumed.text
        assert "turn/start" not in resumed.text and "turn/end" in resumed.text


@pytest.mark.parametrize("graph", [True, False])
async def test_demoted_admin_stops_receiving_another_users_updates(app, graph):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        viewer = uuid.UUID((await two.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            (await session.get(User, viewer)).is_superuser = True
            session.add(task_row(owner, cid, tid="still-running", outcome=None))

        async def demote():
            async with app.state.db.sessions.begin() as session:
                (await session.get(User, viewer)).is_superuser = False
                task = await session.get(Task, "still-running")
                task.finished_at = now_utc()
                task.outcome = "failed"
                task.resolution = {"error": "private failure"}

        path = (
            f"/api/conversations/{cid}/graph" if graph else "/api/tasks/still-running"
        )
        event = b"event: graph" if graph else b"event: snapshot"
        stream = await subscribe(app, two, path, event, demote)
        assert stream.content.count(event) == 1
        assert "private failure" not in stream.text
        assert "event: unavailable" in stream.text
        assert (await two.get(path + "/events")).status_code == 404
        assert (await two.get("/api/me")).status_code == 200


def test_public_events_exclude_private_headers_and_retry_diagnostics():
    def event(kind, data):
        return public_event("task", {"type": kind, "seq": 3, "time": 100, "data": data})

    assert event("request/header", {"secret": "credential"}) is None
    assert event("system/message", {"message": "private"}) is None
    assert event("user/message", {"source": {"kind": "orchmesh-continuation"}}) is None
    retry = event("llm/retry", {"retry": 1, "failure": {"secret": "credential"}})
    assert retry is not None and retry.data == {"retry": 1}
    ended = event("turn/end", {"reason": {"kind": "error", "message": "private"}})
    assert ended is not None and ended.data["reason"] == {"kind": "error"}
