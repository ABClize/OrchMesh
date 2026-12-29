"""Bind task grants and verify receipts without opening a remote connection."""

import hashlib
import re
from collections.abc import Collection
from typing import NamedTuple
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    AgentMcpAccess,
    McpServer,
    Task,
    WorkflowMcpAccess,
)


def public_name(server, name):
    raw = f"mcp__{server}__{name}"
    if re.fullmatch("[A-Za-z0-9_-]{1,64}", raw):
        return raw
    prefix = re.sub(r"[^A-Za-z0-9_-]", "_", raw)[:51]
    return f"{prefix}_{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def connection_grant(item: McpServer) -> dict:
    # Credentials and the reviewed tool catalog can change independently.
    return {
        "id": item.id,
        "name": item.name,
        "revision": hashlib.sha256(item.encrypted_config.encode()).hexdigest(),
        "catalog_revision": (item.last_probe or {}).get("catalog_revision"),
    }


async def owned_servers(
    session: AsyncSession, owner: UUID, ids: Collection[str], *, lock: bool
) -> dict[str, McpServer]:
    if not ids:
        return {}
    query = (
        select(McpServer)
        .where(McpServer.owner_id == owner, McpServer.id.in_(ids))
        .order_by(McpServer.id)
        .execution_options(populate_existing=True)
    )
    rows = await session.scalars(query.with_for_update(read=True) if lock else query)
    return {row.id: row for row in rows}


async def reviewed_servers(session, owner, bindings, *, lock=True):
    """The reviewed endpoint, credentials and catalog must still be current."""
    rows = await owned_servers(session, owner, [b["id"] for b in bindings], lock=lock)
    if len(rows) != len(bindings) or any(
        not b.get("catalog_revision") or connection_grant(rows[b["id"]]) != b
        for b in bindings
    ):
        raise HTTPException(409, "MCP 连接或工具目录已变化，请重新核对授权。")
    return [rows[b["id"]] for b in bindings]


async def agent_servers(
    session, agent, version_id, templates, owner, *, lock=True, pinned=False
) -> tuple[list[McpServer], str | None]:
    """Authors use their tested account. Nobody else inherits that account."""
    if not templates:
        return [], None
    originals = await reviewed_servers(session, agent.owner_id, templates, lock=lock)
    if owner == agent.owner_id:
        return originals, None
    access = await session.get(
        AgentMcpAccess,
        (owner, agent.id, version_id),
        with_for_update={"read": True} if lock else None,
        populate_existing=True,
    )
    if (
        not access
        or access.version_id != version_id
        or (not pinned and agent.published_version != version_id)
        or [(g["name"], g["catalog_revision"]) for g in access.bindings]
        != [(g["name"], g["catalog_revision"]) for g in templates]
    ):
        raise HTTPException(
            403, "请通过「管理 MCP 授权」为此版本授权自己的连接。也可在智能体广场操作。"
        )
    return await reviewed_servers(
        session, owner, access.bindings, lock=lock
    ), access.grant_id


class Connection(NamedTuple):
    grant: dict
    server: McpServer
    catalog: set[str] | None


async def connections(
    session: AsyncSession, task: Task, *, lock: bool = False
) -> dict[str, Connection]:
    """Verify the exact config and catalog without decrypting or contacting MCP."""
    bindings = task.inputs.execution_spec.get("mcps", [])
    grants = {g["id"]: g for g in bindings}
    if not grants or len(grants) != len(bindings):
        return {}
    owner = task.owner_id
    if task.workflow_version_id:
        access = await session.get(
            WorkflowMcpAccess,
            (owner, task.workflow_id, task.workflow_version_id),
            with_for_update={"read": True} if lock else None,
            populate_existing=True,
        )
        if (
            not access
            or access.grant_id != task.inputs.execution_spec.get("workflow_mcp_id")
            or any(g not in access.bindings for g in bindings)
        ):
            return {}
        servers = await owned_servers(session, owner, grants.keys(), lock=lock)
    elif task.agent_id:
        version = task.version
        if not version or version.disabled or version.agent_id != task.agent_id:
            return {}
        agent = await session.get(
            AgentDefinition,
            task.agent_id,
            with_for_update={"read": True} if lock else None,
            populate_existing=True,
        )
        if not agent or agent.archived:
            return {}
        try:
            rows, consent = await agent_servers(
                session,
                agent,
                version.id,
                version.definition.get("mcps", []),
                owner,
                lock=lock,
                pinned=bool(
                    task.parent_id and task.inputs.execution_spec.get("workflow_node")
                ),
            )
        except HTTPException:
            return {}
        if consent != task.inputs.execution_spec.get("mcp_access_id"):
            return {}
        servers = {row.id: row for row in rows}
        if servers.keys() != grants.keys():
            return {}
    else:
        servers = await owned_servers(session, owner, grants.keys(), lock=lock)
    result = {}
    for server in servers.values():
        if not task.agent_id and not task.workflow_version_id and not server.enabled:
            continue
        grant = grants[server.id]
        mode = grant.get("tool_loading")
        if mode not in ("eager", "on-demand") or grant != {
            **connection_grant(server),
            "tool_loading": mode,
        }:
            continue
        catalog = None
        if grant["catalog_revision"]:
            catalog = {
                spec["name"] for spec in (server.last_probe or {}).get("tools", [])
            }
        elif task.agent_id or task.workflow_version_id or mode != "eager":
            continue
        result[server.id] = Connection(grant, server, catalog)
    return result


def bound_connection(tool: str, grants: list[dict], connections: dict) -> bool:
    # McpWrite allows at most 32 letters, digits or hyphens. Even a hashed
    # public_name retains 51 chars, more than the entire 39-char namespace.
    # An ambiguous old binding must never fall back to the first matching name.
    origins = [g for g in grants if tool.startswith(f"mcp__{g['name']}__")]
    if len(origins) != 1:
        return False
    grant = origins[0]
    live = connections.get(grant["id"])
    if not live or live.grant != grant:
        return False
    return live.catalog is None or tool in live.catalog
