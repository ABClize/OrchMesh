import copy
import uuid
from contextlib import aclosing

from conftest import authenticated
from scenarios import seed, task_row

from orchmesh.platform.observation import observe_mcps
from orchmesh.storage import Task


def messages(*calls):
    return [
        {
            "role": "assistant",
            "content": [
                {
                    "type": "toolCall",
                    "id": identifier,
                    "name": name,
                    "arguments": {"token": "private-argument"},
                }
                for identifier, name in calls
            ],
        }
    ]


async def test_graph_mcps_use_task_projection_and_frozen_shared_binding(
    app, monkeypatch
):
    from orchmesh.platform import transcript

    records = {}
    original = transcript.display

    async def display(session, task, live=None):
        if task.status == "running":
            return await original(session, task, live)
        return records[task.id]

    monkeypatch.setattr(transcript, "display", display)
    client = await authenticated(app)
    async with aclosing(client):
        cid, root, child = await seed(app, client)
        async with app.state.db.sessions.begin() as session:
            for identifier in (root, child):
                task = await session.get(Task, identifier)
                task.inputs.execution_spec = {
                    **task.inputs.execution_spec,
                    "agent_id": "agent-" + identifier,
                    "mcps": [{"id": "shared-connection", "name": "maps"}],
                }
                records[task.id] = [
                    *messages(("call-1", "mcp__maps__weather")),
                    {
                        "role": "toolResult",
                        "toolCallId": "call-1",
                        "content": [{"type": "text", "text": "private-result"}],
                        "isError": identifier == child,
                    },
                ]
        graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
        assert len(graph["mcp_calls"]) == 2
        assert {call["mcp_id"] for call in graph["mcp_calls"]} == {
            "mcp:shared-connection"
        }
        assert {call["status"] for call in graph["mcp_calls"]} == {
            "failed",
            "completed",
        }
        assert len({call["id"] for call in graph["mcp_calls"]}) == 2
        assert {call["agent_node_id"] for call in graph["mcp_calls"]} == {
            "agent:agent-" + root,
            "agent:agent-" + child,
        }
        assert "private-argument" not in str(graph)
        assert "private-result" not in str(graph)
        scoped = (
            await client.get(f"/api/conversations/{cid}/graph?root_id={child}")
        ).json()
        assert scoped["mcp_calls"] == []

        # Live updates replace stale persisted output without spawning log readers.
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, child)
            task.outcome = task.resolution = task.finished_at = None
        live = messages(("call-2", "mcp__maps__route"))
        app.state.manager.live[child] = live
        app.state.manager.active_runs.add(child)
        try:
            graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
            calls = [call for call in graph["mcp_calls"] if call["task_id"] == child]
            assert len(calls) == 1
            assert calls[0]["tool_name"] == "route"
            assert calls[0]["status"] == "executing"
            live.append({"role": "toolResult", "toolCallId": "call-2", "isError": True})
            graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
            assert (
                next(call for call in graph["mcp_calls"] if call["task_id"] == child)[
                    "status"
                ]
                == "failed"
            )
        finally:
            app.state.manager.live.pop(child, None)
            app.state.manager.active_runs.discard(child)


def test_legacy_mcp_calls_are_deduplicated_and_not_inferred_successful():
    task = task_row(uuid.uuid4(), "cid", tid="task", legacy=True)
    projection = messages(
        ("one", "mcp__maps__route"),
        ("one", "mcp__maps__route"),
        ("local", "inspect_skill"),
    )
    original = copy.deepcopy(projection)
    calls = observe_mcps(task, projection, attached=False)
    assert len(calls) == 1
    assert calls[0].status == "unknown"
    assert calls[0].mcp_id == "mcp:task:task:maps"
    assert projection == original
    task.outcome = "cancelled"
    assert observe_mcps(task, projection, attached=False)[0].status == "stopped"
    task.id = "another-task"
    assert observe_mcps(task, projection, attached=False)[0].mcp_id != calls[0].mcp_id
