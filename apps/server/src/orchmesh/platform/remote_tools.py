"""Bind official HTTP/SSE transports to the task's frozen grant."""

import asyncio
import hashlib
import json
import re
from collections.abc import Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx2
from fastmcp import Client
from fastmcp.client.transports import SSETransport, StreamableHttpTransport
from jsonschema import Draft202012Validator, SchemaError
from jsonschema.exceptions import ValidationError as SchemaValidationError
from pydantic_ai import ApprovalRequired, CallDeferred, ModelRetry, RunContext, Tool
from pydantic_ai.capabilities import keywords_search
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.tools import ToolDefinition
from pydantic_core import to_jsonable_python
from sqlalchemy import select

from ..storage import (
    Operation,
    PendingAction,
    utc,
)
from .coordination import Claim, authorized
from .delivery import mcp_response
from .dependencies import RunDeps, operation_key
from .mcp_config import decrypt
from .mcp_grants import connections, public_name
from .operations import (
    UNKNOWN_RECEIPT,
    before_write,
    begin_effect,
    identity,
    record_evidence,
    remote_conflict,
)
from .outbound import Destination
from .pauses import clock
from .tool_errors import PlatformToolError

if TYPE_CHECKING:
    from .tasks import Tasks


@dataclass(frozen=True)
class RemoteCall:
    """Process-local context. Both callers use the same reservation and receipt."""

    service: "Tasks"
    token: Claim
    call_id: str
    pause_id: str | None = None


MAX_CATALOG_TOOLS = 256
MAX_CATALOG_BYTES = 1024 * 1024
MAX_TOOL_BYTES = 32 * 1024
MAX_SEARCH_RESULTS = 5
MAX_RECEIPT_BYTES = 1024 * 1024


def search_catalog(
    ctx: RunContext, queries: Sequence[str], tools: Sequence[ToolDefinition]
) -> list[str]:
    """Rank exact MCP names ahead of keyword hits. Keep PA's order for ties."""
    ranked = keywords_search(ctx, queries, tools)
    phrases = set(re.findall(r"[\u3400-\u9fff]{2,}", " ".join(queries)))
    # A single common substring must not crowd out a more specific tool at the
    # result limit. Repeating a query or a word in the description adds no weight.
    matches = {
        tool.name: sum(phrase in (tool.description or "") for phrase in phrases)
        for tool in tools
    }
    exact = {query.strip().lower() for query in queries if query.strip()}
    # A skill can refer to the same tool under different connection names.
    # Match only the complete public suffix in the supplied, authorized catalog.
    named = {
        name
        for name in matches
        if name.lower() in exact
        or (
            name.startswith("mcp__")
            and name.lower().removeprefix("mcp__").partition("__")[2] in exact
        )
    }
    extra = named.union(name for name, count in matches.items() if count).difference(
        ranked
    )
    ranked.extend(t.name for t in tools if t.name in extra)
    return sorted(
        ranked,
        key=lambda name: (
            name.lower() not in exact,
            name not in named,
            name in ctx.discovered_tool_names,
            -matches[name],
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
    # SEP-2322 continuations send another tools/call. This runtime authorizes
    # exactly one outbound submission, even for opaque request_state replies.
    connection = Client(
        transport(
            config["url"], headers=config.get("headers"), httpx_client_factory=client
        ),
        timeout=45,
        input_required_max_rounds=0,
    )
    return MCPToolset(connection, include_instructions=False, prefer_tasks=False)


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
    return _visible(_catalog(config, tools), config, settings)


def _visible(tools, config, settings):
    # Receipt lookup is an internal read bound to an existing operation.
    readers = settings.mcp_receipt_tools.get(config["url"], {}).values()
    return [spec for spec in tools if spec["remote"] not in readers]


def _catalog(config, tools):
    deferred = config.get("toolLoading") == "on-demand"
    if len(tools) > MAX_CATALOG_TOOLS:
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
        # Never persist a partial catalog or silently truncate a reviewed
        # definition. Bound work before handing input to jsonschema.
        size = len(json.dumps(spec, ensure_ascii=False, allow_nan=False).encode())
        remaining -= size + 2
        if size > MAX_TOOL_BYTES or remaining < 0 or len(t.description or "") > 4000:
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
    """Use the same locked grant for discovery, dispatch and receipt verification."""
    live = await connections(session, task, lock=True)
    result = []
    for grant in task.inputs.execution_spec["mcps"]:
        if name is not None and name != grant["name"]:
            continue
        connection = live.get(grant["id"])
        if not connection:
            if name is None and not task.agent_id and not task.workflow_version_id:
                # An optional personal connection can be unavailable.
                result.append({"serverName": grant["name"], "snapshot": None})
                continue
            raise PlatformToolError(
                "MCP_REVOKED", "连接绑定与版本不一致或已撤销，请重新提交任务。"
            )
        row = connection.server
        if connection.catalog is not None:
            # Both loading modes are bounded by the exact reviewed schemas.
            snapshot = (row.last_probe or {})["tools"]
            if name is None:
                if settings.mcp_receipt_tools:
                    snapshot = _visible(snapshot, decrypt(settings, row), settings)
                result.append({"serverName": grant["name"], "snapshot": snapshot})
                continue
            if spec not in snapshot:
                raise PlatformToolError("MCP_REVOKED", "未授权此工具，请重新检测连接。")
        config = decrypt(settings, row)
        if config["toolLoading"] != grant["tool_loading"]:
            raise PlatformToolError("MCP_REVOKED", "工具加载模式已改变。")
        result.append({**config, "serverName": grant["name"]})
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


def _argument_error(error: SchemaValidationError) -> str:
    # Never render jsonschema's message or an arbitrary input key. The schema
    # path identifies explicitly declared properties even through local $refs.
    location: list[str] = []
    path = iter(error.absolute_schema_path)
    selectors = {"properties", "patternProperties", "additionalProperties"}
    for part in error.absolute_path:
        if isinstance(part, int):
            location.append(str(part))
            continue
        kind = next((k for k in path if k in selectors), None)
        key = next(path, None) if kind in {"properties", "patternProperties"} else None
        location.append(part if kind == "properties" and key == part else "<field>")
    if error.validator == "required" and isinstance(error.validator_value, list):
        for field in error.validator_value:
            if field not in error.instance:
                location.append(field)
                break
    field = ".".join(location) or "arguments"
    return f"MCP 参数不符合工具要求，请检查：{field}: {error.validator or 'invalid'}"


def tool(spec: dict) -> Tool[RunDeps]:
    """The remote server owns the schema. Tool.from_schema alone skips validation."""
    validator = Draft202012Validator(spec["schema"])

    async def call(ctx: RunContext[RunDeps], /, **args):
        if error := next(validator.iter_errors(args), None):
            raise ModelRetry(_argument_error(error))
        key = operation_key(ctx)
        if ctx.tool_call_approved:
            key = (ctx.tool_call_metadata or {}).get("operation_id")
            if not key:
                raise PlatformToolError("APPROVAL_INVALID", "找不到原始审批。")
        pid = (
            (ctx.tool_call_metadata or {}).get("pause_id")
            if ctx.tool_call_approved
            else None
        )
        if ctx.tool_call_approved and not pid:
            raise PlatformToolError("APPROVAL_INVALID", "找不到原始审批。")
        request = RemoteCall(
            ctx.deps.app, ctx.deps.turn.token, ctx.tool_call_id or "", pid
        )
        result = await execute_mcp(request, spec, args, key)
        return mcp_response(ctx.deps.turn.delivery, key, result)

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
        or not _visible([spec], servers[0], settings)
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
                tools = await server.list_tools()
                matches = [t for t in tools if t.name == spec["remote"]]
                if _catalog(config, matches) != [spec]:
                    raise ValueError("MCP definition changed")
        except Exception:
            raise PlatformToolError(
                "MCP_NOT_SENT", "无法核实工具定义，本次未执行，请重新检测连接。"
            ) from None
        yield server


async def _approval(session, ctx: RemoteCall, task, config, spec, args, key):
    """Validate the same frozen proposal before and after a remote catalog lookup."""
    grant = next(
        g for g in task.inputs.execution_spec["mcps"] if g["name"] == spec["connection"]
    )
    fingerprint = identity(task.version_id, grant, spec, args)
    if task.workflow_version_id:
        fingerprint = identity(
            str(task.owner_id),
            task.workflow_id,
            task.workflow_version_id,
            task.inputs.execution_spec.get("workflow_mcp_id"),
            ctx.call_id,
            key,
            fingerprint,
        )
    if ctx.pause_id:
        row = await session.get(PendingAction, (task.id, ctx.pause_id, ctx.call_id))
        if (
            not row
            or row.kind != "approval"
            or not row.resolved_at
            or not row.resolution
            or row.resolution.get("granted_epoch") != task.writer_epoch
            or row.resolution.get("answered_by") != str(task.owner_id)
            or row.resolution.get("answer", {}).get("approved") is not True
            or row.payload.get("fingerprint") != fingerprint
            or row.payload.get("operation_id") != key
            or not row.deadline
            or utc(row.deadline) <= await clock(session)
        ):
            raise PlatformToolError(
                "APPROVAL_INVALID", "批准已失效或操作内容发生变化，本次未执行。"
            )
        return
    # A grant can expire during tools/list, after the batch has resumed.
    # Only an unused grant can expire. A past dispatch has its own receipt rules.
    dispatched = (
        select(Operation.operation_id)
        .where(
            Operation.task_id == task.id,
            Operation.operation_id == PendingAction.payload["operation_id"].as_string(),
        )
        .exists()
    )
    previous = await session.scalars(
        select(PendingAction).where(
            PendingAction.task_id == task.id,
            PendingAction.kind == "approval",
            PendingAction.payload["fingerprint"].as_string() == fingerprint,
            ~dispatched,
        )
    )
    for row in previous:
        decision = row.resolution or {}
        if decision.get("closed") == "duplicate":
            continue
        if (
            decision.get("answer", {}).get("approved") is False
            or decision.get("closed") == "expired"
            or not row.deadline
            or utc(row.deadline) <= await clock(session)
        ):
            raise PlatformToolError(
                "APPROVAL_DENIED", "同一操作已被拒绝或过期，请继续其他工作。"
            )
    if spec["remote"] in ctx.service.settings.mcp_trusted_tools.get(config["url"], []):
        return
    if await remote_conflict(session, task, spec["remote"], spec["name"], args):
        raise PlatformToolError("UNCONFIRMED_OPERATION", "操作结果待核实，不能重发。")
    text = json.dumps(args, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if len(text) > 16000 or not text.isprintable():
        raise PlatformToolError(
            "APPROVAL_PREVIEW", "参数过长或含不可见字符，无法完整展示，本次未执行。"
        )
    raise ApprovalRequired(
        metadata={
            "proposal": {
                "operation_id": key,
                "fingerprint": fingerprint,
                "tool": spec["name"],
                "connection": spec["connection"],
                "host": urlsplit(config["url"]).netloc,
                "arguments": text,
            }
        }
    )


def _receipt(value, key: str):
    result = to_jsonable_python(value, bytes_mode="base64")
    # Only the platform can mark a result as ambiguous or failed.
    wrapped = isinstance(result, dict) and (
        result.get("kind") == UNKNOWN_RECEIPT
        or any(field in result for field in ("unknown", "exit_code", "error"))
    )
    if wrapped:
        result = {"mcp_result": result}
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
    # PostgreSQL jsonb rejects embedded NULs, even when escaped. Don't
    # lose the evidence (or reject ordinary text containing a literal \u0000).
    oversized = len(encoded) > MAX_RECEIPT_BYTES
    if oversized or b"\\u0000" in encoded.replace(b"\\\\", b""):
        return {
            "error": "MCP_RESULT_SIZE" if oversized else "MCP_RESULT_ENCODING",
            "operation_id": key,
            "message": "已收到远端答复，无法保存完整正文，不能重复提交。",
            "bytes": len(encoded),
            "sha256": hashlib.sha256(encoded).hexdigest(),
        }, False
    return result, wrapped


async def _dispatch(ctx: RemoteCall, spec: dict, args: dict, key: str):
    service, token = ctx.service, ctx.token
    name = spec["name"]
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        existing = await before_write(session, task.id, key, name, args)
        config = await _granted(session, service.settings, task, spec)
        if existing is not None:
            return existing["result"]

        await _approval(session, ctx, task, config, spec, args, key)

    async with _verified(config, service.settings, spec) as server:
        # A task may be cancelled or a grant revoked while tools/list is in flight.
        async with service.db.sessions.begin() as session:
            task = await authorized(session, token)
            current = await _granted(session, service.settings, task, spec)
            # The original operation ID is the single-use token. Its unique intent
            # and the final approval check share the task's locked transaction.
            await _approval(session, ctx, task, current, spec, args, key)
            lookup = service.settings.mcp_receipt_tools.get(current["url"], {}).get(
                spec["remote"]
            )
            existing = await begin_effect(
                session,
                task,
                key,
                name,
                args,
                remote=spec["remote"],
                lookup_tool=lookup,
            )
            if existing is not None:
                return existing["result"]
        # A protocol error, invalid result or timeout can follow a committed write.
        # Do not let a ModelRetry from MCP trigger another submission.
        try:
            async with asyncio.timeout(50):
                value = await server.direct_call_tool(
                    spec["remote"],
                    args,
                    metadata={"orchmesh.dev/operation": key} if lookup else None,
                )
            result, wrapped = _receipt(value, key)
        except Exception:
            raise CallDeferred(metadata={"operation_id": key}) from None

        async def verify(session, task):
            return await _granted(session, service.settings, task, spec)

        return await record_evidence(
            service, token, key, name, args, result, mcp_wrapped=wrapped, verify=verify
        )


async def execute_mcp(ctx: RemoteCall, spec: dict, args: dict, key: str):
    try:
        return await _dispatch(ctx, spec, args, key)
    except CallDeferred:
        service, token = ctx.service, ctx.token
        if not service.settings.mcp_receipt_tools:
            raise

    # Both replay of an unfinished intent and a lost reply arrive here.
    # One read only. Neither absence nor a failed lookup authorizes a resend.
    review = CallDeferred(metadata={"operation_id": key})

    async def verify(session, task):
        # A lookup can race with revocation. Check before reading and before
        # committing any recovered evidence or disclosing it to the model.
        try:
            config = await _granted(session, service.settings, task, spec)
        except PlatformToolError:
            raise review from None
        if (
            service.settings.mcp_receipt_tools.get(config["url"], {}).get(
                spec["remote"]
            )
            != lookup
        ):
            raise review
        return config

    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        op = await session.get(Operation, (task.id, key))
        if not op or not op.lookup_tool or op.writer_epoch != token.epoch:
            raise review
        lookup = op.lookup_tool
        config = await verify(session, task)

    try:
        async with asyncio.timeout(15), _connection(config, service.settings) as server:
            evidence = await server.direct_call_tool(lookup, {"operation_id": key})
        if (
            not isinstance(evidence, dict)
            or evidence.get("state") != "committed"
            or evidence.get("operation_id") != key
            or evidence.get("tool") != spec["remote"]
            or evidence.get("request_hash") != identity(args)
            or evidence.get("result") is None
        ):
            raise ValueError("Unverified receipt")
        result, wrapped = _receipt(evidence["result"], key)
    except Exception:
        raise review from None

    return await record_evidence(
        service,
        token,
        key,
        spec["name"],
        args,
        result,
        mcp_wrapped=wrapped,
        verify=verify,
        via_lookup=True,
    )
