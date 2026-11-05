import copy
from contextlib import aclosing

from conftest import authenticated
from test_observation import seed

from orchmesh.dsh.messages import Messages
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


async def test_graph_mcps_use_task_projection_and_frozen_shared_binding(app):
    client = await authenticated(app)
    async with aclosing(client):
        cid, root, child = await seed(app, client)
        async with app.state.db.sessions.begin() as session:
            for identifier in (root, child):
                task = await session.get(Task, identifier)
                task.agent_id = "agent-" + identifier
                task.definition = {
                    "name": identifier,
                    "mcps": [{"id": "shared-connection", "name": "maps"}],
                }
                task.messages = [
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
            task.status = "running"
        live = Messages(messages(("call-2", "mcp__maps__route")))
        app.state.manager.live[child] = live
        try:
            graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
            calls = [call for call in graph["mcp_calls"] if call["task_id"] == child]
            assert len(calls) == 1
            assert calls[0]["tool_name"] == "route"
            assert calls[0]["status"] == "executing"
            live.messages.append(
                {"role": "toolResult", "toolCallId": "call-2", "isError": True}
            )
            graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
            assert (
                next(call for call in graph["mcp_calls"] if call["task_id"] == child)[
                    "status"
                ]
                == "failed"
            )
        finally:
            app.state.manager.live.pop(child, None)


def test_legacy_mcp_calls_are_deduplicated_and_not_inferred_successful():
    task = Task(id="task", definition={}, status="completed", version_id="assistant-v1")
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
    task.status = "stopped"
    assert observe_mcps(task, projection, attached=False)[0].status == "stopped"
    task.id = "another-task"
    assert observe_mcps(task, projection, attached=False)[0].mcp_id != calls[0].mcp_id
