from contextlib import aclosing

from conftest import authenticated
from scenarios import seed

from orchmesh.platform.observation import public_event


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
