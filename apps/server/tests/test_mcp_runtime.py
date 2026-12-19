"""The official Python MCP transports, authenticated and exercised over TCP."""

import asyncio
import socket
import uuid
from contextlib import aclosing, asynccontextmanager

import pytest
import uvicorn
from conftest import authenticated
from mcp.server import MCPServer
from scenarios import configure, start
from starlette.responses import PlainTextResponse
from test_agent_mcp import publish_trial
from test_platform import DEFINITION

from orchmesh.platform.remote_tools import (
    discover,
    invoke,
    local_schema,
    profiles,
    public_name,
)
from orchmesh.storage import Task


@asynccontextmanager
async def endpoint(transport):
    mcp = MCPServer("test", log_level="ERROR")
    effects = []
    seen = []

    @mcp.tool()
    def get_marker(value: str) -> str:
        effects.append(value)
        return "verified"

    sse = transport == "sse"
    api = (
        mcp.sse_app()
        if sse
        else mcp.streamable_http_app(stateless_http=True, json_response=True)
    )

    async def protected(scope, receive, send):
        if scope["type"] == "http":
            seen.append(scope["method"])
            headers = dict(scope["headers"])
            if (
                headers.get(b"authorization") != b"Bearer local-mcp-acceptance-token"
                or headers.get(b"x-acceptance-key") != b"header-proof"
            ):
                await PlainTextResponse("denied", 403)(scope, receive, send)
                return
        await api(scope, receive, send)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(protected, log_level="error", ws="none"))
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        await serving
                        pytest.fail("MCP did not start")
                    await asyncio.sleep(0.01)
            yield f"http://127.0.0.1:{port}/" + ("sse" if sse else "mcp"), effects, seen
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, 5)


@pytest.mark.parametrize(
    "transport,loading",
    [
        ("streamable-http", "eager"),
        ("streamable-http", "on-demand"),
        ("sse", "eager"),
        ("sse", "on-demand"),
    ],
)
async def test_published_agent_uses_only_shared_author_mcp(app, transport, loading):
    manager = configure(app)
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with (
        aclosing(author),
        aclosing(caller),
        endpoint(transport) as (url, effects, methods),
    ):
        app.state.manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        author_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        shared = (
            await author.post(
                "/api/mcp",
                json={
                    "name": "shared",
                    "tool_loading": loading,
                    "url": url,
                    "transport": transport,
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
            configs = await profiles(
                session, manager.settings, await session.get(Task, tid)
            )
        assert len(configs) == 1
        main_cid = (await author.post("/api/conversations")).json()["id"]
        main_tid = await manager.admit(
            author_id, main_cid, "Main tool isolation", "main-mcp-proof"
        )
        async with manager.db.sessions() as session:
            main_configs = await profiles(
                session, manager.settings, await session.get(Task, main_tid)
            )
        assert main_configs == []

        assert "header-proof" not in str((await caller.get("/api/agents")).json())
        specs, failed = await discover(configs, manager.settings)
        assert not failed
        [spec] = specs
        assert spec["name"] == "mcp__shared__get_marker"
        assert spec["deferred"] == (loading == "on-demand")
        assert "acceptance-token" not in str(spec)
        # Saving an unchanged editor must not rotate the grant to this active task.
        saved = await author.put(f"/api/mcp/{shared['id']}", json={"url": url})
        assert saved.status_code == 200 and saved.json()["probe"]["ok"]
        token = await start(manager, tid)
        for _ in range(2):
            result = await invoke(manager, token, spec, {"value": "once"}, "call")
            assert "verified" in str(result)
        assert effects == ["once"]
        if transport == "sse":
            assert "GET" in methods and "POST" in methods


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


@pytest.mark.parametrize("transport", ["streamable-http", "sse"])
async def test_real_http_probe_authentication_and_credential_isolation(app, transport):
    one = await authenticated(app)
    two = await authenticated(app, "two@example.com")
    async with (
        aclosing(one),
        aclosing(two),
        endpoint(transport) as (url, effects, methods),
    ):
        app.state.manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        saved = await one.post(
            "/api/mcp",
            json={
                "url": url,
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
            json={"url": url, "token": "local-mcp-acceptance-token"},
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
        assert not effects
        if transport == "sse":
            assert "GET" in methods and "POST" in methods


async def test_tool_loading_is_per_connection_across_both_transports(app):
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
        ).status_code == 200
        assert (
            await client.put(path, json={**body, "tool_loading": "other"})
        ).status_code == 422
        sse = (await client.put(path, json={**body, "transport": "sse"})).json()
        assert sse["tool_loading"] == "on-demand"
        assert sse["has_credentials"]
        eager = (await client.put(path, json={**body, "tool_loading": "eager"})).json()
        assert eager["transport"] == "sse" and eager["tool_loading"] == "eager"


def test_names_bound_provider_length_and_external_schema_lookups_are_denied():
    long = "🧾" * 80
    label = public_name("source", long)
    assert len(label) <= 64 and label.isascii()
    assert label != public_name("source", long + "a")
    for ref in ("$ref", "$recursiveRef", "$dynamicRef"):
        assert not local_schema(
            {"anyOf": [{"items": {ref: "https://outside.invalid"}}]}
        )
        assert local_schema({"items": {ref: "#/$defs/Item"}})


async def test_local_endpoint_is_unreachable_without_server_trust(app):
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, requests),
    ):
        item = (
            await client.post("/api/mcp", json={"url": url, "token": "test"})
        ).json()
        probe = await client.post(
            f"/api/mcp/{item['id']}/probe", json={"id": item["id"]}
        )
        assert not probe.json()["ok"]
        assert not requests and not effects


def test_search_matches_chinese_phrases_inside_descriptions_and_keeps_latin_tokens():
    from types import SimpleNamespace

    from pydantic_ai.tools import ToolDefinition

    from orchmesh.platform.remote_tools import search_catalog

    ctx = SimpleNamespace(discovered_tool_names=set())
    weather = ToolDefinition(name="mcp__store__weather", description="查询地区天气。")
    receipt = ToolDefinition(
        name="mcp__store__proof", description="查询订单物流签收凭证。"
    )
    tools = [weather, receipt]
    assert search_catalog(ctx, ["签收凭证"], tools) == [receipt.name]
    assert search_catalog(ctx, ["store", "物流"], tools) == [receipt.name, weather.name]
    assert search_catalog(ctx, ["weather"], tools) == [weather.name]
    assert search_catalog(ctx, ["wea"], tools) == []
    ctx.discovered_tool_names.add(receipt.name)
    assert search_catalog(ctx, ["store", "物流"], tools) == [weather.name, receipt.name]
