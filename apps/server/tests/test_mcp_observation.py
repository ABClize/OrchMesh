import copy
import uuid
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

from conftest import authenticated
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from scenarios import seed, task_row

from orchmesh.platform import transcript
from orchmesh.platform.observation import observe_mcps
from orchmesh.platform.operations import UNKNOWN_RECEIPT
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
        async with app.state.manager.model_run(child):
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
        app.state.manager.live.pop(child, None)


async def test_repeated_mcp_call_id_pairs_each_step_in_preview_graph_and_trace(
    monkeypatch,
):
    task = task_row(uuid.uuid4(), "cid", outcome=None)
    tool = "mcp__maps__route"
    raw = []
    for result in (
        "ok",
        {"error": "blocked"},
        {"kind": UNKNOWN_RECEIPT, "unknown": True},
    ):
        raw.extend(
            [
                ModelResponse([ToolCallPart(tool, {}, "shared")]),
                ModelRequest([ToolReturnPart(tool, result, "shared")]),
            ]
        )
    live = {task.id: transcript.project(raw[:-1])}
    preview = await transcript.display(None, task, live)
    pending = observe_mcps(task, preview, attached=True)
    assert [c.status for c in pending] == ["completed", "failed", "executing"]
    assert len({c.id for c in pending}) == 3
    assert live[task.id] == transcript.project(raw[:-1])

    monkeypatch.setattr(
        transcript,
        "entries",
        AsyncMock(return_value=[SimpleNamespace(message=m) for m in raw]),
    )
    task.outcome = "succeeded"
    saved = await transcript.display(None, task)
    calls = observe_mcps(task, saved, attached=False)
    assert [c.status for c in calls] == ["completed", "failed", "unknown"]
    assert [c.id for c in calls] == [c.id for c in pending]
    events = transcript.events(task, saved)
    ids = [e["data"]["callId"] for e in events if e["type"] == "tool/call"]
    assert ids == [
        e["data"]["message"]["source"]["callId"]
        for e in events
        if e["type"] == "tool/result"
    ]
    assert [f"{task.id}:{cid}" for cid in ids] == [c.id for c in calls]
    assert all(m.parts[0].tool_call_id == "shared" for m in raw)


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
