"""Bind official HTTP/SSE transports to the task's frozen grant."""

import asyncio
import hashlib
import json
import re
from collections.abc import Sequence
from contextlib import AsyncExitStack, asynccontextmanager

import httpx2
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from jsonschema import Draft202012Validator, SchemaError
from pydantic_ai import CallDeferred, ModelRetry, RunContext, Tool
from pydantic_ai.capabilities import keywords_search
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition
from pydantic_core import to_jsonable_python

from ..storage import AgentDefinition, AgentVersion, McpServer, Operation
from .admission import connection_grant
from .coordination import authorized
from .dependencies import RunDeps, operation_key
from .mcp import decrypt
from .operations import intent, record
from .outbound import Destination
from .tool_errors import PlatformToolError

MAX_CATALOG_TOOLS = 256
MAX_CATALOG_BYTES = 1024 * 1024
MAX_TOOL_BYTES = 32 * 1024
MAX_SEARCH_RESULTS = 5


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
    exact = {query.strip().lower() for query in queries}
    return sorted(
        ranked,
        key=lambda name: (
            name.lower() not in exact,
            name in ctx.discovered_tool_names,
            name not in specific,
        ),
    )[:MAX_SEARCH_RESULTS]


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
    return _catalog(config, tools)


def _catalog(config, tools):
    deferred = config.get("toolLoading") == "on-demand"
    if deferred and len(tools) > MAX_CATALOG_TOOLS:
        raise ValueError("Too many MCP tools")
    names = set()
    remaining = MAX_CATALOG_BYTES
    result = []
    for t in tools:
        # Discovery runs before a PA RunContext exists. Respect the same MCP
        # Apps visibility as MCPToolset.get_tools, including at live recheck.
        match t.meta:
            case {"ui": {"visibility": visibility}} if isinstance(visibility, list):
                if "model" not in visibility:
                    continue
        spec = {
            "name": public_name(config["serverName"], t.name),
            "description": (t.description or t.name)[:4000],
            "schema": t.input_schema,
            "deferred": deferred,
            "connection": config["serverName"],
            "remote": t.name,
        }
        if deferred:
            # Never persist a partial catalog or silently truncate a reviewed
            # definition. Bound work before handing input to jsonschema.
            size = len(json.dumps(spec, ensure_ascii=False, allow_nan=False).encode())
            remaining -= size + 2
            if (
                size > MAX_TOOL_BYTES
                or remaining < 0
                or len(t.description or "") > 4000
            ):
                raise ValueError("MCP catalog too large")
            if spec["name"] in names:
                raise ValueError("Ambiguous MCP tool")
            names.add(spec["name"])
        if not local_schema(t.input_schema):
            continue
        try:
            Draft202012Validator.check_schema(t.input_schema)
        except SchemaError:
            # An invalid declaration must not disable the rest of this server.
            continue
        result.append(spec)
    return result


async def profiles(session, settings, task, name=None, *, spec=None):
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
        allowed = row and row.owner_id == owner and (task.agent_id or row.enabled)
        current = connection_grant(row) if allowed else None
        if name is None and (
            binding.get("catalog_revision") or (current and current["catalog_revision"])
        ):
            # Never substitute a newer catalog during resume, or contact an
            # unprobed server to fill in missing definitions.
            snapshot = row.last_probe["tools"] if current == binding else None
            result.append({"serverName": binding["name"], "snapshot": snapshot})
            continue
        if current is None or current != binding:
            raise PlatformToolError(
                "MCP_REVOKED", "连接已改变或不再授权，请重新提交任务。"
            )
        config = decrypt(settings, row)
        if config["toolLoading"] == "on-demand":
            if name is None:
                result.append({"serverName": binding["name"], "snapshot": None})
                continue
            if not current["catalog_revision"] or spec not in row.last_probe["tools"]:
                raise PlatformToolError("MCP_REVOKED", "未授权此工具，请重新检测连接。")
        result.append({**config, "serverName": binding["name"]})
    return result


async def discover(connections, settings):
    # Discovery is inside read_turn's DBOS step. Its public result is replayable.
    slots = asyncio.Semaphore(6)

    async def read(config):
        if "snapshot" in config or config.get("toolLoading") == "on-demand":
            return config.get("snapshot")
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


def tool(spec: dict) -> Tool[RunDeps]:
    """The remote server owns the schema. Tool.from_schema alone skips validation."""
    validator = Draft202012Validator(spec["schema"])

    async def call(ctx: RunContext[RunDeps], /, **args):
        if not validator.is_valid(args):
            raise ModelRetry("请根据 MCP 工具参数定义修正输入。")
        return await _execute(ctx, spec, args)

    registered = Tool[RunDeps].from_schema(
        call,
        name=spec["name"],
        description=spec["description"],
        json_schema=spec["schema"],
        takes_ctx=True,
        sequential=True,
    )
    registered.defer_loading = spec["deferred"]
    return registered


async def _granted(session, settings, task, spec):
    servers = await profiles(session, settings, task, spec["connection"], spec=spec)
    if (
        len(servers) != 1
        or spec["name"] != public_name(servers[0]["serverName"], spec["remote"])
        or spec["deferred"] != (servers[0]["toolLoading"] == "on-demand")
    ):
        raise PlatformToolError("MCP_REVOKED", "连接不再授权。")
    return servers[0]


@asynccontextmanager
async def _verified(config, settings, spec):
    # Use the same MCP session for verification and dispatch. A failed read
    # before reserving a write is never an unknown external effect.
    async with AsyncExitStack() as stack:
        try:
            async with asyncio.timeout(25):
                server = await stack.enter_async_context(_connection(config, settings))
                if spec["deferred"]:
                    tools = await server.list_tools()
                    matches = [t for t in tools if t.name == spec["remote"]]
                    if _catalog(config, matches) != [spec]:
                        raise ValueError("MCP definition changed")
        except Exception:
            raise PlatformToolError(
                "MCP_NOT_SENT", "无法核实工具定义，本次未执行，请重新检测连接。"
            ) from None
        yield server


async def _execute(ctx: RunContext[RunDeps], spec: dict, args: dict):
    service, token = ctx.deps.app, ctx.deps.turn.token
    key = operation_key(ctx)
    name = spec["name"]
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        config = await _granted(session, service.settings, task, spec)
        if await session.get(Operation, (task.id, key)):
            # Replays never contact the server, including pending operations.
            existing = await intent(session, task, key, name, args)
            assert existing is not None
            return existing["result"]

    async with _verified(config, service.settings, spec) as server:
        # A task may be cancelled or a grant revoked while tools/list is in flight.
        async with service.db.sessions.begin() as session:
            task = await authorized(session, token)
            await _granted(session, service.settings, task, spec)
            existing = await intent(
                session, task, key, name, args, connection=spec["connection"]
            )
            if existing is not None:
                return existing["result"]
        # A protocol error with a response is different from losing that response.
        try:
            async with asyncio.timeout(50):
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
