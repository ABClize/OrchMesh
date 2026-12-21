"""Exercise the installed MCP toolset and OrchMesh catalog over loopback ASGI."""

import asyncio
from unittest.mock import patch
from uuid import UUID

import httpx2
from fastmcp.client.transports import StreamableHttpTransport
from mcp import types as t
from mcp.server import Server
from orchmesh.platform import agent, remote_tools
from orchmesh.platform.coordination import Claim
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

SCHEMA = {"type": "object", "properties": {}}
catalog = {
    "stock": t.Tool(name="stock", input_schema=SCHEMA),
    "adjust": t.Tool(name="adjust", input_schema=SCHEMA),
    "ui_only": t.Tool(
        name="ui_only", input_schema=SCHEMA, _meta={"ui": {"visibility": ["app"]}}
    ),
}
granted = set(catalog)
events, hooks, business = [], [], []


def identify(ctx):
    assert ctx.request.headers["x-mock-account"] == "fixture"
    return ctx.protocol_version


async def list_tools(ctx, params):
    events.append((identify(ctx), "list"))
    return t.ListToolsResult(
        tools=[t for name, t in catalog.items() if name in granted]
    )


async def call_tool(ctx, params):
    granted_now = params.name in granted
    events.append((identify(ctx), "call", params.name, granted_now))
    if granted_now:
        business.append(params.name)
    value = "ok" if granted_now else "denied"
    return t.CallToolResult(
        content=[t.TextContent(type="text", text=value)], is_error=not granted_now
    )


server = Server("fixture", on_list_tools=list_tools, on_call_tool=call_tool)
app = server.streamable_http_app(stateless_http=True, json_response=True)


def factory(headers=None, timeout=None, auth=None, *, follow_redirects=False):
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        trust_env=False,
        headers=headers,
        timeout=timeout,
        auth=auth,
        follow_redirects=False,
    )


async def hook(ctx, call, name, args):
    hooks.append(name)
    return await call(name, args)


def toolset():
    transport = StreamableHttpTransport(
        "http://localhost:8042/mcp",
        headers={"x-mock-account": "fixture"},
        httpx_client_factory=factory,
    )
    return MCPToolset(
        transport,
        prefer_tasks=False,
        process_tool_call=hook,
        include_instructions=False,
        read_timeout=3,
    )


async def main():
    ctx = RunContext(deps=None, model=TestModel(), usage=RunUsage())
    async with app.router.lifespan_context(app):
        with patch.object(remote_tools, "_connection", lambda *args: toolset()):
            for mode in ("eager", "on-demand"):
                found = await remote_tools.list_tools(
                    {"serverName": "stockroom", "toolLoading": mode}, None
                )
                print("OrchMesh", mode, [(t["remote"], t["deferred"]) for t in found])
                assert {t["remote"] for t in found} == set(catalog)
            eager = await remote_tools.list_tools(
                {"serverName": "stockroom", "toolLoading": "eager"}, None
            )

            def model_fn(messages, info):
                names = [t.name for t in info.function_tools]
                print("FunctionModel request names", names)
                assert "mcp__stockroom__ui_only" in names
                return ModelResponse(parts=[TextPart(content="observed")])

            low = Agent(
                model=FunctionModel(model_fn),
                deps_type=agent.Turn,
                toolsets=[agent.available],
            )
            deps = agent.Turn(
                Claim("task", "root", UUID(int=0), "conversation", 1),
                {},
                "",
                "fixture",
                eager,
                0,
                10,
                2,
            )
            assert (await low.run("fixture", deps=deps)).output == "observed"
            events.clear()
        async with toolset() as tools:
            allowed = tools.filtered(lambda c, d: d.name == "stock")
            raw = await tools.list_tools()
            model = await tools.get_tools(ctx)
            filtered = await allowed.get_tools(ctx)
            print(
                "raw:",
                [t.name for t in raw],
                "model:",
                list(model),
                "filtered:",
                list(filtered),
            )
            assert (
                set(model) == {"stock", "adjust"}
                and set(filtered) == {"stock"}
                and len(raw) == 3
            )
            assert await allowed.call_tool("stock", {}, ctx, filtered["stock"]) == "ok"
            assert await tools.direct_call_tool("adjust", {}) == "ok"
            assert hooks == ["stock"]
            print("hooks:", hooks, "business:", business, "events:", events)
            granted.remove("stock")
            assert "stock" in await allowed.get_tools(ctx)
            try:
                await tools.direct_call_tool("stock", {})
            except ModelRetry as exc:
                print("revoked:", type(exc).__name__, str(exc))
            else:
                raise AssertionError("expected denial")
            assert business == ["stock", "adjust"]
            catalog["new"] = t.Tool(name="new", input_schema=SCHEMA)
            granted.add("new")
            print("cached:", [t.name for t in await tools.list_tools()])
        async with toolset() as fresh:
            print("fresh:", [t.name for t in await fresh.list_tools()])
        async with toolset() as callonly:
            before = len(events)
            assert await callonly.direct_call_tool("adjust", {}) == "ok"
            print("direct new client:", events[before:])
            assert [e[1] for e in events[before:]] == ["call", "list"]
        async with toolset() as tested:
            approved = await tested.list_tools()
            old = next(t for t in approved if t.name == "adjust")
            catalog["adjust"] = t.Tool(
                name="adjust",
                input_schema={
                    "type": "object",
                    "properties": {"extra": {"type": "integer"}},
                },
            )
            assert old.input_schema != catalog["adjust"].input_schema
            before = len(events)
            assert await tested.direct_call_tool("adjust", {}) == "ok"
            assert [e[1] for e in events[before:]] == ["call"]
            print("schema changed after listing:", events[before:])
        print("final events:", events, "business:", business, "hook:", hooks)


asyncio.run(main())
