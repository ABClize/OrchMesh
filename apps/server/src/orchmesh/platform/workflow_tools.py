"""Reviewed tool choices and account-specific consent for a workflow version."""

import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from ..storage import McpServer, WorkflowMcpAccess
from .mcp_grants import connection_grant, reviewed_servers
from .operations import identity
from .workflow_graph import RESERVED_FIELDS, WorkflowGraph, WorkflowTool


class WorkflowConsent(BaseModel, extra="forbid"):
    revision: int = Field(gt=0, strict=True)
    version_id: str = Field(min_length=1, max_length=64)
    tools: dict[str, str] = Field(min_length=1, max_length=64)


class WorkflowAccess(BaseModel, from_attributes=True):
    version_id: str
    grant_id: str
    tools: dict[str, WorkflowTool]


def choice(server, spec) -> WorkflowTool | None:
    """Expose only flat scalar ports. The full schema stays on the server."""
    schema = spec["schema"]
    if schema.get("type") != "object":
        return None
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    kinds = {"string": "text", "integer": "integer", "boolean": "boolean"}
    ports = {}
    for field, rule in properties.items():
        kind = rule.get("type") if isinstance(rule, dict) else None
        if not isinstance(kind, str) or kind not in kinds:
            continue
        if field in RESERVED_FIELDS:
            continue
        ports[field] = kinds[kind]
    if set(required) - ports.keys():
        return None
    try:
        return WorkflowTool.model_validate(
            {
                "key": identity(connection_grant(server), spec),
                "connection": server.name,
                "name": spec["remote"],
                "parameters": ports,
                "required": required,
            }
        )
    except ValidationError:
        return None


async def catalog(session, owner, *, lock=False):
    rows = select(McpServer).where(McpServer.owner_id == owner).order_by(McpServer.id)
    if lock:
        rows = rows.with_for_update(read=True).execution_options(populate_existing=True)
    result = {}
    for server in await session.scalars(rows):
        probe = server.last_probe or {}
        if not probe.get("ok") or not probe.get("catalog_revision"):
            continue
        for spec in probe["tools"]:
            if option := choice(server, spec):
                result[option.key] = (option, server, spec)
    return result


def selected(graph: WorkflowGraph):
    return {n.id: n.tool for n in graph.nodes if n.operation == "mcp" and n.tool}


async def grant(session, owner, key, graph: WorkflowGraph, body: WorkflowConsent):
    options = selected(graph)
    if {k: t.key for k, t in options.items()} != body.tools:
        raise HTTPException(409, "工具清单已变化，请重新核对当前版本。")
    servers = {}
    available = await catalog(session, owner, lock=True)
    for tool in options.values():
        item = available.get(tool.key)
        if not item or item[0] != tool:
            raise HTTPException(409, "工具或连接已变化，请在节点中重新选择本人的工具。")
        _, server, spec = item
        servers[server.id] = {
            **connection_grant(server),
            "tool_loading": "on-demand" if spec["deferred"] else "eager",
        }
    pk = (owner, key, body.version_id)
    access = await session.get(WorkflowMcpAccess, pk, with_for_update=True)
    if access:
        return access
    access = WorkflowMcpAccess(
        owner_id=owner,
        workflow_id=key,
        version_id=body.version_id,
        grant_id=str(uuid.uuid4()),
        bindings=[servers[k] for k in sorted(servers)],
        tools={k: t.model_dump(mode="json") for k, t in options.items()},
    )
    session.add(access)
    return access


async def snapshot(session, owner, release) -> dict:
    """Only grant the tools needed for the selected trial or complete run."""
    if not release.graph:
        return {}
    tools = selected(release.graph)
    used = {n.id for n in release.nodes if n.operation == "mcp"}
    if not used:
        return {}
    access = await session.get(
        WorkflowMcpAccess,
        (owner, release.workflow_id, release.version_id),
        with_for_update={"read": True},
        populate_existing=True,
    )
    if not access or access.tools != {
        k: t.model_dump(mode="json") for k, t in tools.items()
    }:
        raise HTTPException(403, "请先确认本版本的 MCP 工具授权。")
    names = {tools[k].connection for k in used}
    bindings = [b for b in access.bindings if b["name"] in names]
    if len(bindings) != len(names):
        raise HTTPException(403, "工作流授权与工具不匹配。")
    await reviewed_servers(
        session,
        owner,
        [{k: v for k, v in b.items() if k != "tool_loading"} for b in bindings],
    )
    return {"workflow_mcp_id": access.grant_id, "mcps": bindings}
