"""Bound skills receive the official filesystem dependency before model input."""

import asyncio
import json
import uuid
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from test_session_lifecycle import admit, configure

import orchmesh.platform.engine as engine_module
import orchmesh.platform.skill_runtime as skill_runtime_module
import orchmesh.platform.skills as skill_module
from orchmesh.config import Settings
from orchmesh.platform.sessions import SessionLog
from orchmesh.storage import Task


@pytest.mark.parametrize(
    "bound,executing", [(False, False), (True, False), (False, True), (True, True)]
)
@pytest.mark.parametrize("has_peer", [False, True])
async def test_skill_environment_is_ready_without_granting_execution(
    app, monkeypatch, bound, executing, has_peer
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    skill = {"name": "runtime-proof", "description": "Proof", "content": "SKILL_BODY"}
    loader = AsyncMock(return_value=[skill] if bound else [])
    monkeypatch.setattr(skill_module, "task_skills", loader)
    guidance = [{"name": "runtime-proof", "guidance": "BOUND_RUNTIME_GUIDANCE"}]
    guidance_loader = AsyncMock(return_value=guidance if bound else [])
    monkeypatch.setattr(skill_runtime_module, "skill_runtime_guidance", guidance_loader)
    start = AsyncMock(return_value=({"helper": "/fake/helper", "hash": "test"}, {}))
    monkeypatch.setattr(manager.sandboxes, "start", start)
    captured = {}

    class Input:
        def write(self, value):
            packet = json.loads(value)
            if "config" in packet:
                captured.update(packet["config"])

        async def drain(self):
            pass

    class Output:
        async def __aiter__(self):
            for packet in [
                {
                    "type": "scope",
                    "id": "scope",
                    "sessionId": captured["sessionId"],
                    "startSeq": 0,
                },
                {
                    "type": "result",
                    "phase": "completed",
                    "events": [],
                    "endSeqExclusive": 0,
                },
            ]:
                yield (json.dumps(packet) + "\n").encode()

    class Process:
        returncode = None
        stdin = Input()
        stdout = Output()
        stderr = Mock(read=AsyncMock(return_value=b""))

        async def wait(self):
            self.returncode = 0
            return 0

    monkeypatch.setattr(
        engine_module.asyncio,
        "create_subprocess_exec",
        AsyncMock(return_value=Process()),
    )
    monkeypatch.setattr(
        engine_module, "read_session", AsyncMock(return_value=SessionLog(True, 0, []))
    )
    async with aclosing(client):
        owner, cid, task_id = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.sandbox = executing
            task.definition = {
                **task.definition,
                "skills": [{"id": "frozen-skill", "revision": "frozen-revision"}]
                if bound
                else [],
                "tools": []
                if bound and not executing
                else ["execution", "collaboration"],
            }
            # Root IDs are not a substitute for explicit owner filtering. The
            # context should contain other assignments, never the caller itself.
            for identifier, task_owner, root_id in (
                ("foreign", uuid.uuid4(), task.root_id),
                ("unrelated", owner, "another-root"),
                *([("peer", owner, task.root_id)] if has_peer else []),
            ):
                session.add(
                    Task(
                        id=identifier,
                        owner_id=task_owner,
                        request_id=identifier,
                        conversation_id=cid,
                        root_id=root_id,
                        parent_id=task_id,
                        definition={},
                        prompt="Other assignment",
                        status="completed",
                    )
                )
        await manager.run(task_id, False, None)
    assert captured["skills"] == ([skill] if bound else [])
    assert bool(captured["remote"]) is (bound or executing)
    assert captured["execution"] is executing
    collaboration = json.loads(
        next(
            part["text"]
            for part in captured["promptParts"]
            if part["name"] == "orchmesh-collaboration"
        )
    )["collaboration"]
    assert [item["id"] for item in collaboration] == (["peer"] if has_peer else [])
    runtime_parts = [
        part
        for part in captured["promptParts"]
        if part["name"] == "orchmesh-skill_runtime_guidance"
    ]
    assert bool(runtime_parts) is bound
    if bound:
        assert (
            json.loads(runtime_parts[0]["text"])["skill_runtime_guidance"] == guidance
        )
    guidance_loader.assert_awaited_once()
    discovery = next(
        part
        for part in captured["promptParts"]
        if part["name"] == "orchmesh-agent-discovery"
    )
    discovery_state = json.loads(discovery["text"])
    assert discovery_state["discovery_tool"] == "discover_agents"
    assert discovery_state["delegation_enabled"] == (not bound or executing)
    assert discovery_state["catalog_included"]
    assert discovery_state["agents"] == [] and discovery_state["total"] == 0
    environment = json.loads(
        next(
            part["text"]
            for part in captured["promptParts"]
            if part["name"] == "orchmesh-execution_environment"
        )
    )["execution_environment"]
    assert environment["workspace_scope"] == "conversation"
    assert environment["workspace_persistent"]
    assert environment["filesystem_ready"] is (bound or executing)
    assert environment["filesystem_read_tools_ready"] is (bound or executing)
    assert environment["execution_tools_ready"] is executing
    if bound or executing:
        start.assert_awaited_once()
        assert start.await_args.args[0].id == task_id
        assert start.await_args.kwargs == {"inputs": []}
    else:
        start.assert_not_awaited()
    if bound and not executing:
        assert "request_execution" not in {tool["name"] for tool in captured["tools"]}
    if executing:
        assert "request_execution" in {tool["name"] for tool in captured["tools"]}


async def test_filesystem_only_composition_keeps_execution_tools_unmounted():
    runtime = Settings(_env_file=None).runtime_dir
    fixture = Path(__file__).parent / "fixtures" / "remote_capabilities_probe.mjs"
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(fixture),
        str(runtime),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(proc.communicate(), 15)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, error.decode() + output.decode()
