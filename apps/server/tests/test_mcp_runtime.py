"""Official MCP server + official DSH bridge; no real model is used here."""

import asyncio
import json
import uuid
from contextlib import aclosing
from pathlib import Path

import httpx
import pytest
from conftest import authenticated
from test_agent_mcp import publish_trial
from test_platform import DEFINITION
from test_runtime_policies import model_server, worker_probe
from test_session_lifecycle import configure

from orchmesh.config import Settings
from orchmesh.platform.mcp import agent_task_mcps
from orchmesh.storage import Task

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("loading", ["eager", "on-demand"])
async def test_published_agent_uses_shared_author_mcp_in_the_production_worker(
    app, monkeypatch, mcp_service, tmp_path, loading
):
    manager = configure(app, monkeypatch)
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(author), aclosing(caller):
        author_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        shared = (
            await author.post(
                "/api/mcp",
                json={
                    "name": "shared",
                    "tool_loading": loading,
                    "url": mcp_service.replace("/mcp", "/auth"),
                    "token": "local-mcp-acceptance-token",
                    "headers": {"X-Acceptance-Key": "header-proof"},
                },
            )
        ).json()
        assert shared["tool_loading"] == loading
        probe = (
            await author.post(
                f"/api/mcp/{shared['id']}/probe", json={"id": shared["id"]}
            )
        ).json()
        assert [entry["name"] for entry in probe["tools"]] == [
            "mcp__shared__get_marker"
        ]
        await connection_for_unselected(author, "unselected")
        await connection_for_unselected(caller, "shared")
        agent = (
            await author.post(
                "/api/agents", json={**DEFINITION, "mcps": [{"id": shared["id"]}]}
            )
        ).json()["id"]
        await publish_trial(author, manager, author_id, agent)
        cid = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        tid = await manager.admit(
            caller_id, cid, "Shared connection proof", "shared-proof"
        )
        async with manager.db.sessions() as session:
            configs = await agent_task_mcps(
                session, manager.settings, await session.get(Task, tid)
            )
        assert len(configs) == 1
        main_cid = (await author.post("/api/conversations")).json()["id"]
        main_tid = await manager.admit(
            author_id, main_cid, "Main tool isolation", "main-mcp-proof"
        )
        async with manager.db.sessions() as session:
            main_configs = await agent_task_mcps(
                session, manager.settings, await session.get(Task, main_tid)
            )
        assert main_configs == []
        async with model_server("mcp__shared__get_marker") as (url, main_requests):
            await worker_probe(
                tmp_path / "main",
                url,
                {
                    "name": "unused_platform_tool",
                    "description": "Not called",
                    "parameters": {},
                },
                mcps=main_configs,
            )
        assert all(
            not tool["function"]["name"].startswith("mcp__")
            for tool in main_requests[0]["tools"]
        )
        main_result = next(
            message
            for message in main_requests[1]["messages"]
            if message["role"] == "tool"
        )
        assert "unknown tool" in main_result["content"]
        target = "mcp__shared__get_marker"
        loader = "mcp__shared__load_tools"
        actions = [(target, {})]
        if loading == "on-demand":
            actions.insert(0, (loader, {"tools": ["get_marker"]}))
        async with model_server(sequence=actions) as (url, requests):
            packets = await worker_probe(
                tmp_path / "child",
                url,
                {
                    "name": "unused_platform_tool",
                    "description": "Not called",
                    "parameters": {},
                },
                mcps=configs,
            )
        names = [
            {
                t["function"]["name"]
                for t in req["tools"]
                if t["function"]["name"].startswith("mcp__")
            }
            for req in requests
        ]
        assert len(names) == len(actions) + 1
        assert names[0] == ({loader} if loading == "on-demand" else {target})
        assert target in names[-1]
        assert "MCP_AUTOLOAD_OK" in requests[-1]["messages"][-1]["content"]
        if loading == "on-demand":
            assert "get_marker" in requests[0]["messages"][0]["content"]
            async with model_server(None) as (url, fresh):
                await worker_probe(
                    tmp_path / "child",
                    url,
                    {
                        "name": "unused_platform_tool",
                        "description": "Not called",
                        "parameters": {},
                    },
                    mcps=configs,
                    task_id="fresh-worker",
                )
            assert {
                t["function"]["name"]
                for t in fresh[0]["tools"]
                if t["function"]["name"].startswith("mcp__")
            } == {loader}
        assert "local-mcp-acceptance-token" not in json.dumps(requests)
        assert any(
            packet["type"] == "result" and packet["phase"] == "completed"
            for packet in packets
        )
        # Resuming the same native Session must use the current task's tools,
        # even when its history contains a successful MCP call.
        async with model_server() as (url, resumed_requests):
            resumed = await worker_probe(
                tmp_path / "child",
                url,
                {
                    "name": "unused_platform_tool",
                    "description": "Not called",
                    "parameters": {},
                },
                mcps=main_configs,
                task_id="after-mcp-disabled",
            )
        assert (
            "On-demand tools from MCP server shared"
            not in resumed_requests[0]["messages"][0]["content"]
        )
        assert any(
            message["role"] == "tool" and "MCP_AUTOLOAD_OK" in message["content"]
            for message in resumed_requests[0]["messages"]
        )
        assert all(
            not tool["function"]["name"].startswith("mcp__")
            for request in resumed_requests
            for tool in request["tools"]
        )
        assert any(
            packet["type"] == "result" and packet["phase"] == "completed"
            for packet in resumed
        )
        async with httpx.AsyncClient() as client:
            stats = (await client.get(mcp_service.replace("/mcp", "/stats"))).json()
            assert stats["calls"] == 1 and stats["sessions"] == 0


async def connection_for_unselected(client, name):
    response = await client.post(
        "/api/mcp",
        json={
            "name": name,
            "url": "https://unselected.invalid/mcp",
            "token": "never-use-this-token",
        },
    )
    assert response.status_code == 200


@pytest.fixture
async def mcp_service():
    process = await asyncio.create_subprocess_exec(
        "node",
        str(FIXTURES / "mcp_server.mjs"),
        str(Settings().runtime_dir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        assert process.stdout
        ready = await asyncio.wait_for(process.stdout.readline(), 10)
        assert ready, "MCP fixture did not start"
        yield json.loads(ready)["url"]
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_official_dsh_bridge_discovers_and_invokes_mcp_tool_once(
    mcp_service, transport
):
    endpoint = (
        mcp_service.replace("/mcp", "/sse") if transport == "sse" else mcp_service
    )
    process = await asyncio.create_subprocess_exec(
        "node",
        str(FIXTURES / "mcp_bridge_probe.mjs"),
        str(Settings().runtime_dir),
        endpoint,
        transport,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(process.communicate(), 15)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode == 0, error.decode()
    result = json.loads(output)
    assert result["schemas"][0]["name"] == "mcp__acceptance__get_marker"
    assert not result["result"]["isError"]
    assert "MCP_AUTOLOAD_OK" in result["result"]["content"][0]["text"]
    async with httpx.AsyncClient() as client:
        stats = await client.get(mcp_service.replace("/mcp", "/stats"))
        assert stats.json()["calls"] == 1
        assert stats.json()["sessions"] == 0


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_real_http_probe_authentication_and_credential_isolation(
    app, mcp_service, transport
):
    one = await authenticated(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        endpoint = mcp_service.replace(
            "/mcp", "/sse-auth" if transport == "sse" else "/auth"
        )
        saved = await one.post(
            "/api/mcp",
            json={
                "url": endpoint,
                "transport": transport,
                "token": "wrong-token",
                "headers": {"X-Acceptance-Key": "header-proof"},
            },
        )
        assert saved.status_code == 200
        item = saved.json()
        checked = await one.post(
            f"/api/mcp/{item['id']}/probe", json={"id": item["id"]}
        )
        assert checked.status_code == 200 and not checked.json()["ok"]
        assert "wrong-token" not in checked.text
        updated = await one.put(
            f"/api/mcp/{item['id']}",
            json={"url": endpoint, "token": "local-mcp-acceptance-token"},
        )
        assert updated.status_code == 200
        assert updated.json()["transport"] == transport
        checked = await one.post(
            f"/api/mcp/{item['id']}/probe", json={"id": item["id"]}
        )
        assert checked.json()["ok"], checked.text
        assert len(checked.json()["tools"]) == 1
        assert "local-mcp-acceptance-token" not in (await one.get("/api/mcp")).text
        assert (await two.get("/api/mcp")).json() == []
        async with httpx.AsyncClient() as client:
            stats = (await client.get(mcp_service.replace("/mcp", "/stats"))).json()
            assert stats["calls"] == 0
            assert stats["sessions"] == 0
            if transport == "sse":
                assert stats["sseGet"] > 0 and stats["ssePost"] > 0


async def test_tool_loading_is_per_connection_and_sse_is_eager(app):
    client = await authenticated(app)
    async with aclosing(client):
        body = {"url": "https://example.com/mcp"}
        default = (await client.post("/api/mcp", json=body)).json()
        assert default["tool_loading"] == "eager"
        path = "/api/mcp/" + default["id"]
        demand = {**body, "tool_loading": "on-demand"}
        assert (await client.put(path, json=demand)).json()[
            "tool_loading"
        ] == "on-demand"
        # An older editor omits both fields when rotating credentials.
        updated = await client.put(path, json={**body, "token": "private-test"})
        assert updated.json()["tool_loading"] == "on-demand"
        assert "private-test" not in updated.text
        assert (
            await client.put(path, json={**demand, "transport": "sse"})
        ).status_code == 422
        assert (
            await client.put(path, json={**body, "tool_loading": "other"})
        ).status_code == 422
        sse = (await client.put(path, json={**body, "transport": "sse"})).json()
        assert sse["tool_loading"] == "eager"
        assert sse["has_credentials"]
