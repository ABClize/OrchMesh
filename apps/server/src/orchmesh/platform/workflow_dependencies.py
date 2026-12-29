"""Resolve only dependencies recorded by a server-owned workflow publication."""

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, AgentVersion, Task
from .mcp_grants import agent_servers, connection_grant
from .skills import freeze_skills


async def resolve(
    session: AsyncSession,
    owner,
    binding: dict,
    *,
    admitted: bool,
):
    agent = await session.get(
        AgentDefinition,
        binding["agent_id"],
        with_for_update={"read": True},
        populate_existing=True,
    )
    version = await session.get(
        AgentVersion, binding["version_id"], populate_existing=True
    )
    if (
        not agent
        or agent.archived
        or (not admitted and not agent.published_version)
        or not version
        or version.disabled
        or version.agent_id != agent.id
    ):
        raise HTTPException(409, "工作流依赖的智能体版本不可用。")
    await freeze_skills(session, version.definition.get("skills", []))
    servers, consent = await agent_servers(
        session,
        agent,
        version.id,
        version.definition.get("mcps", []),
        owner,
        pinned=True,
    )
    grant = {
        "agent_id": agent.id,
        "version_id": version.id,
        "skills": [s["id"] for s in version.definition.get("skills", [])],
        "mcp_access_id": consent,
        "mcps": [connection_grant(s) for s in servers],
    }
    if admitted and binding != grant:
        raise HTTPException(403, "工作流原连接或授权已失效。")
    return version, servers, grant


async def for_child(session, parent: Task, node_id: str, request):
    """Caller holds the task lock. No public submission accepts a node override."""
    binding = parent.inputs.execution_spec.get("workflow_grants", {}).get(node_id)
    if (
        not parent.workflow_version_id
        or not binding
        or request.agent_id != binding["agent_id"]
        or request.version_id != binding["version_id"]
    ):
        raise HTTPException(403, "工作流节点未获授权。")
    return await resolve(session, parent.owner_id, binding, admitted=True)
