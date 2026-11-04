"""Official MCP server + official DSH bridge; no real model is used here."""

import asyncio
import json
from contextlib import aclosing
from pathlib import Path

import httpx
import pytest
from conftest import authenticated

from orchmesh.config import Settings

FIXTURES = Path(__file__).parent / "fixtures"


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
