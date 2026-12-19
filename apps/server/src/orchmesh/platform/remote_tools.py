"""Bind official HTTP/SSE transports to the task's frozen grant."""

import asyncio
import hashlib
import json
import re
from collections.abc import Sequence

import httpx2
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from pydantic_ai import CallDeferred, ModelRetry, RunContext
from pydantic_ai.capabilities import keywords_search
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition
from pydantic_core import to_jsonable_python

from ..storage import AgentDefinition, AgentVersion, McpServer
from .admission import connection_grant
from .coordination import authorized
from .mcp import decrypt
from .operations import intent, record
from .outbound import Destination
from .tool_errors import PlatformToolError


def search_catalog(
    ctx: RunContext, queries: Sequence[str], tools: Sequence[ToolDefinition]
) -> list[str]:
    """Keep PA's word ranking. Han phrases need not have spaces around them."""
    ranked = keywords_search(ctx, queries, tools)
    phrases = set(re.findall(r"[\u3400-\u9fff]{2,}", " ".join(queries)))
    specific = {
        tool.name
        for tool in tools
        if any(phrase in (tool.description or "") for phrase in phrases)
    }
    # Fold in substring matches without reordering equal results or exposing
    # anything outside the deferred tools supplied by Pydantic AI.
    extra = specific.difference(ranked)
    ranked.extend(t.name for t in tools if t.name in extra)
    return sorted(
        ranked,
        key=lambda name: (name in ctx.discovered_tool_names, name not in specific),
    )


def _connection(config, settings):
    def client(headers=None, timeout=None, auth=None, *, follow_redirects=False):
        # FastMCP asks for redirects by default. The configured endpoint owns
        # the credentials, so refuse redirects even within an origin.
        return httpx2.AsyncClient(
            trust_env=False,
            transport=Destination(settings, config["url"], mcp=True),
            headers=headers,
            auth=auth,
            follow_redirects=False,
            timeout=timeout or 30,
        )

    transport = (
        SSETransport if config["transport"] == "sse" else StreamableHttpTransport
    )
    return MCPToolset(
        transport(
            config["url"], headers=config.get("headers"), httpx_client_factory=client
        ),
        include_instructions=False,
        prefer_tasks=False,
        read_timeout=45,
    )


def public_name(server, name):
    raw = f"mcp__{server}__{name}"
    if re.fullmatch("[A-Za-z0-9_-]{1,64}", raw):
        return raw
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", raw)[:51]
    return f"{prefix}_{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def local_schema(value):
    if isinstance(value, list):
        return all(local_schema(item) for item in value)
    if isinstance(value, dict):
        for k, v in value.items():
            if k in {"$ref", "$dynamicRef", "$recursiveRef"} and not (
                isinstance(v, str) and v.startswith("#")
            ):
                return False
            if not local_schema(v):
                return False
    return True


async def list_tools(config, settings):
    async with asyncio.timeout(25), _connection(config, settings) as server:
        tools = await server.list_tools()
    result = []
    for t in tools:
        if not local_schema(t.input_schema):
            continue
        result.append(
            {
                "name": public_name(config["serverName"], t.name),
                "description": (t.description or t.name)[:4000],
                "schema": t.input_schema,
                "deferred": config.get("toolLoading") == "on-demand",
                "connection": config["serverName"],
                "remote": t.name,
            }
        )
    return result


async def profiles(session, settings, task, name=None):
    owner = task.owner_id
    grants = task.inputs.execution_spec["mcps"]
    if task.agent_id:
        version = await session.get(AgentVersion, task.version_id)
        if not version or version.agent_id != task.agent_id.removeprefix("draft:"):
            raise PlatformToolError("MCP_BINDING", "智能体版本不可用。")
        definition = await session.get(AgentDefinition, version.agent_id)
        bound = version.definition.get("mcps", [])
        if not definition or [g["id"] for g in grants] != [b["id"] for b in bound]:
            raise PlatformToolError("MCP_BINDING", "连接绑定与版本不一致。")
        owner = definition.owner_id
    result = []
    for binding in grants:
        if name and name != binding["name"]:
            continue
        row = await session.get(
            McpServer, binding["id"], with_for_update={"read": True}
        )
        if (
            not row
            or row.owner_id != owner
            or (not task.agent_id and not row.enabled)
            or binding != connection_grant(row)
        ):
            raise PlatformToolError(
                "MCP_REVOKED", "连接已改变或不再授权，请重新提交任务。"
            )
        result.append({**decrypt(settings, row), "serverName": binding["name"]})
    return result


async def discover(connections, settings):
    # Discovery is inside read_turn's DBOS step. Its public result is replayable.
    slots = asyncio.Semaphore(6)

    async def read(config):
        async with slots:
            try:
                return await list_tools(config, settings)
            except Exception:
                return None

    catalogs = await asyncio.gather(*(read(c) for c in connections))
    failed = [
        c["serverName"]
        for c, group in zip(connections, catalogs, strict=True)
        if group is None
    ]
    return [spec for group in catalogs if group for spec in group], failed


async def invoke(service, token, spec, args, key):
    name = spec["name"]
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        servers = await profiles(session, service.settings, task, spec["connection"])
        if len(servers) != 1 or name != public_name(
            servers[0]["serverName"], spec["remote"]
        ):
            raise PlatformToolError("MCP_REVOKED", "连接不再授权。")
        existing = await intent(
            session, task, key, name, args, connection=spec["connection"]
        )
        if existing is not None:
            return existing["result"]
    # A protocol error with a response is different from losing that response.
    try:
        async with (
            asyncio.timeout(50),
            _connection(servers[0], service.settings) as server,
        ):
            value = await server.direct_call_tool(spec["remote"], args)
            result = to_jsonable_python(value, bytes_mode="base64")
            if len(json.dumps(result, ensure_ascii=False)) > 128000:
                result = {
                    "error": "MCP_RESULT_SIZE",
                    "message": "已收到远端答复，内容过大，不能重复提交。",
                }
    except ModelRetry:
        result = {"error": "MCP_ERROR", "message": "远端返回错误，请检查操作结果。"}
    except Exception:
        raise CallDeferred(metadata={"operation_id": key}) from None
    return await record(service, token, key, name, args, result)
