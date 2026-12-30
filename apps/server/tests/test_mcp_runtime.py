"""The official Python MCP transports, authenticated and exercised over TCP."""

import asyncio
import socket
import uuid
from contextlib import aclosing, asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
import uvicorn
from conftest import authenticated
from mcp.server import MCPServer
from pydantic_ai import ModelRetry
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition
from scenarios import admit, configure, start
from sqlalchemy import select
from starlette.responses import PlainTextResponse
from test_agent_mcp import authorize_mcp, publish_trial
from test_platform import DEFINITION
from toolkit import all_tools, invoke

from orchmesh.platform.remote_tools import (
    MAX_CATALOG_TOOLS,
    MAX_SEARCH_RESULTS,
    MAX_TOOL_BYTES,
    _catalog,
    discover,
    local_schema,
    profiles,
    public_name,
    search_catalog,
    tool,
)
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import McpServer, Operation, Task


@asynccontextmanager
async def endpoint(transport, *, tokens=None):
    mcp = MCPServer("test", log_level="ERROR")
    effects = []
    seen = []

    @mcp.tool()
    def get_marker(value: str) -> str:
        effects.append(value)
        return "verified"

    @mcp.tool(meta={"ui": {"visibility": ["app"]}})
    def ui_only() -> str:
        return "never expose to the model"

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
            token = headers.get(b"authorization")
            valid = {b"Bearer local-mcp-acceptance-token"}
            if tokens is not None:
                tokens.append(token)
                valid.add(b"Bearer personal-token")
            if (
                token not in valid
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
async def test_published_agent_uses_only_personal_mcp(app, transport, loading):
    tokens = []
    manager = configure(app)
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with (
        aclosing(author),
        aclosing(caller),
        endpoint(transport, tokens=tokens) as (url, effects, methods),
    ):
        app.state.manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        manager.settings.mcp_trusted_tools = {url: ["get_marker"]}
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
        assert set(probe) == {"ok", "tools"}
        assert set(probe["tools"][0]) == {"name", "description"}
        assert (await author.get("/api/mcp")).json()[0]["probe"] == probe
        assert tokens and set(tokens) == {b"Bearer local-mcp-acceptance-token"}
        tokens.clear()
        personal = (
            (
                await caller.post(
                    "/api/mcp",
                    json={
                        "name": "shared",
                        "tool_loading": loading,
                        "url": url,
                        "transport": transport,
                        "token": "personal-token",
                        "headers": {"X-Acceptance-Key": "header-proof"},
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert (
            await caller.post(
                f"/api/mcp/{personal['id']}/probe", json={"id": personal["id"]}
            )
        ).json() == probe
        after_probe = methods.copy()
        tokens.clear()
        await connection_for_unselected(author, "unselected")
        agent = (
            await author.post(
                "/api/agents", json={**DEFINITION, "mcps": [{"id": shared["id"]}]}
            )
        ).json()["id"]
        choices = (await author.get(f"/api/agents/{agent}/mcp")).json()
        assert (
            next(c["tools"] for c in choices if c["id"] == shared["id"])
            == probe["tools"]
        )
        await publish_trial(author, manager, author_id, agent)
        await authorize_mcp(caller, agent)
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
        assert tool(spec).defer_loading == spec["deferred"]
        # Eager affects model visibility only. Both modes must use the exact
        # reviewed catalog, without contacting the remote during discovery.
        assert set(configs[0]) == {"serverName", "snapshot"}
        assert "header-proof" not in str(configs)
        assert await discover(configs, manager.settings) == (specs, [])
        assert methods == after_probe
        assert "acceptance-token" not in str(spec)
        # Saving an unchanged editor must not rotate the grant to this active task.
        saved = await caller.put(f"/api/mcp/{personal['id']}", json={"url": url})
        assert saved.status_code == 200 and saved.json()["probe"]["ok"]
        token = await start(manager, tid)
        turn = replace(all_tools(token), external=(spec,))
        # Tool.from_schema accepts arbitrary Python values. The platform must
        # reject invalid input before reserving a receipt or contacting MCP.
        traffic = methods.copy()
        with pytest.raises(ModelRetry, match=r"value: type"):
            await invoke(manager, token, spec["name"], {"value": 42}, "call", turn=turn)
        assert methods == traffic and not effects
        for attempt in range(2):
            result = await invoke(
                manager, token, spec["name"], {"value": "once"}, "call", turn=turn
            )
            assert "verified" in str(result)
            if attempt:
                assert methods == traffic
            else:
                traffic = methods.copy()
        assert effects == ["once"]
        assert tokens and set(tokens) == {b"Bearer personal-token"}
        if transport == "sse":
            assert "GET" in methods and "POST" in methods


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ({"count": "private-value"}, "items.0.count: type"),
        ({}, "items.0.count: required"),
        ({"count": 2, "private-key": "private-value"}, "items.0: additionalProperties"),
        (
            {"count": 2, "labels": {"private-key": "private-value"}},
            "items.0.labels.<field>: type",
        ),
    ],
)
async def test_mcp_retry_reports_only_declared_fields_and_error_category(
    item, expected
):
    spec = {
        "name": "mcp__orders__check",
        "description": "Check a batch",
        "deferred": True,
        "schema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"$ref": "#/$defs/Item"}}
            },
            "$defs": {
                "Item": {
                    "type": "object",
                    "properties": {
                        "count": {"type": "integer"},
                        "labels": {
                            "type": "object",
                            "additionalProperties": {"type": "integer"},
                        },
                    },
                    "required": ["count"],
                    "additionalProperties": False,
                },
            },
        },
    }
    turn = replace(all_tools(None), external=(spec,))
    with pytest.raises(ModelRetry) as retry:
        await invoke(None, None, spec["name"], {"items": [item]}, turn=turn)
    assert expected in str(retry.value)
    assert "private" not in str(retry.value)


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


def test_deferred_tool_with_more_distinct_chinese_matches_survives_the_cutoff():
    ctx = SimpleNamespace(discovered_tool_names=set())
    tools = [
        ToolDefinition(name=f"mcp__warehouse__item_{n}", description="盘点库存数量。")
        for n in range(MAX_SEARCH_RESULTS)
    ]
    handover = ToolDefinition(
        name="mcp__warehouse__handover", description="核对早班装车情况和交接单。"
    )
    queries = ["库存 库存", "库存", "早班 交接"]
    for catalog in (tools + [handover], [handover] + tools):
        result = search_catalog(ctx, queries, catalog)
        assert result == [handover.name, *(t.name for t in tools[:-1])]

    ctx.discovered_tool_names.add(handover.name)
    assert search_catalog(ctx, queries, tools + [handover]) == [t.name for t in tools]
    assert search_catalog(ctx, [*queries, handover.name], tools + [handover])[0] == (
        handover.name
    )


async def test_unprobed_and_failed_catalogs_never_contact_the_server_during_discovery(
    app,
):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, methods),
    ):
        manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        saved = await client.post(
            "/api/mcp",
            json={"name": "unavailable", "url": url, "tool_loading": "on-demand"},
        )
        identifier = saved.json()["id"]
        path = f"/api/mcp/{identifier}"
        await client.put(path + "/state", json={"id": identifier, "enabled": True})
        for stage in ("unprobed", "old-summary", "failed"):
            if stage == "old-summary":
                async with manager.db.sessions.begin() as session:
                    row = await session.get(McpServer, identifier)
                    row.last_probe = {"ok": True, "tools": [{"name": "old"}]}
                # A successful v2.5 probe did not freeze the parameter schemas.
                assert (await client.get("/api/mcp")).json()[0]["probe"] is None
            if stage == "failed":
                probe = await client.post(path + "/probe", json={"id": identifier})
                assert not probe.json()["ok"] and methods
            traffic = methods.copy()
            _, _, tid = await admit(manager, client, request_id=stage)
            async with manager.db.sessions() as session:
                configs = await profiles(
                    session, manager.settings, await session.get(Task, tid)
                )
            assert await discover(configs, manager.settings) == ([], ["unavailable"])
            assert methods == traffic and not effects


@pytest.mark.parametrize("change", ["disable", "delete", "rotate", "switch-to-eager"])
async def test_unprobed_on_demand_grant_can_expire_without_blocking_other_work(
    app, change
):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, methods),
    ):
        manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        saved = await client.post(
            "/api/mcp",
            json={"name": "optional", "url": url, "tool_loading": "on-demand"},
        )
        identifier = saved.json()["id"]
        path = f"/api/mcp/{identifier}"
        await client.put(path + "/state", json={"id": identifier, "enabled": True})
        _, _, tid = await admit(manager, client)
        if change == "disable":
            changed = await client.put(
                path + "/state", json={"id": identifier, "enabled": False}
            )
        elif change == "delete":
            changed = await client.delete(path)
        else:
            update = (
                {"token": "rotated"}
                if change == "rotate"
                else {"tool_loading": "eager"}
            )
            changed = await client.put(path, json={"url": url, **update})
        assert changed.status_code == 200

        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            configs = await profiles(session, manager.settings, task)
            assert await discover(configs, manager.settings) == ([], ["optional"])
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await profiles(session, manager.settings, task, "optional")
        assert not methods and not effects


@pytest.mark.parametrize("loading", ["on-demand", "eager"])
async def test_catalog_refresh_does_not_change_a_tasks_grant(app, monkeypatch, loading):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, methods),
    ):
        manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        manager.settings.mcp_trusted_tools = {url: ["get_marker"]}
        saved = await client.post(
            "/api/mcp",
            json={
                "name": "shared",
                "url": url,
                "tool_loading": loading,
                "token": "local-mcp-acceptance-token",
                "headers": {"X-Acceptance-Key": "header-proof"},
            },
        )
        identifier = saved.json()["id"]
        path = f"/api/mcp/{identifier}"
        await client.put(path + "/state", json={"id": identifier, "enabled": True})

        async def refresh():
            assert (await client.post(path + "/probe", json={"id": identifier})).json()[
                "ok"
            ]

        async def catalog(tid):
            async with manager.db.sessions() as session:
                task = await session.get(Task, tid)
                configs = await profiles(session, manager.settings, task)
                [grant] = task.inputs.execution_spec["mcps"]
                row = await session.get(McpServer, identifier)
                assert "acceptance-token" not in str(row.last_probe)
                assert "header-proof" not in str(row.last_probe)
                assert "schema" not in str(grant)
            return grant, await discover(configs, manager.settings)

        await refresh()
        _, _, tid = await admit(manager, client, request_id="before")
        before, ([spec], _) = await catalog(tid)
        await refresh()
        assert await catalog(tid) == (before, ([spec], []))
        token = await start(manager, tid)
        turn = replace(all_tools(token), external=(spec,))
        original = MCPToolset.list_tools

        async def changed_schema(server):
            declarations = await original(server)
            declaration = next(t for t in declarations if t.name == "get_marker")
            declaration.input_schema["title"] = "New version"
            return declarations

        monkeypatch.setattr(MCPToolset, "list_tools", changed_schema)
        with pytest.raises(PlatformToolError, match="MCP_NOT_SENT"):
            await invoke(manager, token, spec["name"], {"value": "blocked"}, turn=turn)
        assert not effects
        async with manager.db.sessions() as session:
            assert await session.scalar(select(Operation)) is None

        await refresh()
        traffic = methods.copy()
        assert await catalog(tid) == (before, ([], ["shared"]))
        with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
            await invoke(manager, token, spec["name"], {"value": "blocked"}, turn=turn)
        _, _, new_tid = await admit(manager, client, request_id="after")
        after, ([latest], _) = await catalog(new_tid)
        assert after["revision"] == before["revision"]
        assert after["catalog_revision"] != before["catalog_revision"]
        assert latest["schema"]["title"] == "New version"
        assert methods == traffic and not effects

        async def rotate_during_listing(server):
            declarations = await changed_schema(server)
            rotated = await client.put(path, json={"url": url, "token": "revoked"})
            assert rotated.status_code == 200 and rotated.json()["probe"] is None
            return declarations

        monkeypatch.setattr(MCPToolset, "list_tools", rotate_during_listing)
        token = await start(manager, new_tid)
        turn = replace(all_tools(token), external=(latest,))
        with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
            await invoke(
                manager, token, latest["name"], {"value": "blocked"}, turn=turn
            )
        assert not effects
        async with manager.db.sessions() as session:
            assert await session.scalar(select(Operation)) is None


def test_search_exact_remote_names_survive_mixed_queries_and_the_result_limit():
    ctx = SimpleNamespace(discovered_tool_names=set())
    generic = [
        ToolDefinition(name=f"mcp__store__summary_{n}", description="签收回执和应收。")
        for n in range(MAX_SEARCH_RESULTS)
    ]
    lookup = ToolDefinition(name="mcp__store__receivable", description="按订单查发票。")
    proof = ToolDefinition(
        name="mcp__store__delivery_proof", description="按订单查物流。"
    )
    queries = [" receivable ", "DELIVERY_PROOF", "应收", "签收 回执"]
    for catalog in (generic + [proof, lookup], [lookup, proof] + generic):
        result = search_catalog(ctx, queries, catalog)
        assert len(result) == MAX_SEARCH_RESULTS
        assert set(result[:2]) == {lookup.name, proof.name}
        assert search_catalog(ctx, ["receiv"], catalog) == []
        # Exact qualified names take precedence even over an undiscovered alias.
        ctx.discovered_tool_names.add(generic[-1].name)
        assert (
            search_catalog(ctx, queries + [generic[-1].name], catalog)[0]
            == generic[-1].name
        )


def test_search_short_name_keeps_connections_separate_and_handles_nested_separators():
    first, second = "mcp__a__check__stock", "mcp__b__check__stock"
    ctx = SimpleNamespace(discovered_tool_names={first})
    catalog = [
        ToolDefinition(name="mcp__other__report", description="查询库存。"),
        ToolDefinition(name=first),
        ToolDefinition(name=second),
    ]
    found = search_catalog(ctx, ["库存", "check__stock"], catalog)
    assert found[:2] == [second, first]
    assert search_catalog(ctx, ["stock", "库存"], catalog)[0] == catalog[0].name
    assert first not in search_catalog(ctx, [first], [catalog[-1]])


def test_catalog_limits_and_exact_search():
    ctx = SimpleNamespace(discovered_tool_names=set())
    tools = [ToolDefinition(name=f"mcp__store__tool_{n}") for n in range(20)]
    assert len(search_catalog(ctx, ["store"], tools)) == MAX_SEARCH_RESULTS
    assert search_catalog(ctx, [tools[-1].name], tools)[0] == tools[-1].name

    config = {"serverName": "store", "toolLoading": "on-demand"}
    sample = SimpleNamespace(name="one", description="Tool", input_schema={}, meta=None)
    with pytest.raises(ValueError, match="Too many"):
        _catalog(config, [sample] * (MAX_CATALOG_TOOLS + 1))
    with pytest.raises(ValueError, match="Ambiguous"):
        _catalog(config, [sample, sample])
    sample.input_schema = {"description": "字" * (MAX_TOOL_BYTES // 2)}
    with pytest.raises(ValueError, match="too large"):
        _catalog(config, [sample])
