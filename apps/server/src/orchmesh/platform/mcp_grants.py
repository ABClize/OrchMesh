"""Bind task grants and verify receipts without opening a remote connection."""

import hashlib
import re
from collections.abc import Collection
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, McpServer, Task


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
    if task.agent_id:
        version = task.version
        if not version or version.agent_id != task.agent_id:
            return {}
        # Loading is a runtime detail. Every other field must match the
        # immutable version, even if a task grant matches a newer server.
        frozen = [
            {k: v for k, v in grant.items() if k != "tool_loading"}
            for grant in bindings
        ]
        if frozen != version.definition.get("mcps", []):
            return {}
        author = select(AgentDefinition.owner_id).where(
            AgentDefinition.id == task.agent_id, AgentDefinition.archived.is_(False)
        )
        owner = await session.scalar(
            author.with_for_update(read=True) if lock else author
        )
        if not owner:
            return {}
    servers = await owned_servers(session, owner, grants.keys(), lock=lock)
    result = {}
    for server in servers.values():
        if not task.agent_id and not server.enabled:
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
        elif task.agent_id or mode != "eager":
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
