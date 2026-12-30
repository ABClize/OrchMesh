"""Authoring hints, separate from the executable graph and its grants."""

from typing import Literal

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, AgentVersion, Skill, SkillRevision, WorkflowDraft
from . import workflow_tools
from .mcp_grants import connection_grant, owned_servers
from .skills import SKILL_TITLE, published_revision
from .workflow_graph import Subflow


class SkillHint(BaseModel):
    title: str | None = None
    id: str
    name: str
    revision: str
    description: str
    mode: Literal["automatic", "manual", "unavailable"]


class AgentResources(BaseModel):
    agent_id: str
    version_id: str
    skills: list[SkillHint]
    connections: dict[str, list[str] | None]


class ToolHint(BaseModel):
    description: str
    parameters: dict[str, str]


class WorkflowResources(BaseModel):
    subflows: list[Subflow]
    agents: list[AgentResources]
    skills: list[SkillHint]
    tools: dict[str, ToolHint]


def _hint(spec: dict, fields: dict) -> ToolHint:
    properties = spec["schema"].get("properties", {})
    return ToolHint(
        description=spec.get("description", "")[:500],
        parameters={
            name: prop["description"][:300]
            for name, prop in properties.items()
            if name in fields
            and isinstance(prop, dict)
            and isinstance(prop.get("description"), str)
        },
    )


async def resources(session: AsyncSession, draft: WorkflowDraft) -> WorkflowResources:
    owner = draft.owner_id
    pinned = {
        n["binding"]["version_id"] for n in draft.graph["nodes"] if n.get("binding")
    }
    # A graph is user input. Even a guessed binding must not disclose someone
    # else's agent configuration or a candidate that hasn't been published.
    agents = (
        await session.execute(
            select(
                AgentVersion.agent_id,
                AgentVersion.id,
                AgentVersion.definition["skills"].label("skills"),
                AgentVersion.definition["mcps"].label("mcps"),
            )
            .join(AgentDefinition, AgentDefinition.id == AgentVersion.agent_id)
            .where(
                AgentDefinition.owner_id == owner,
                AgentDefinition.archived.is_(False),
                AgentDefinition.published_version.is_not(None),
                AgentVersion.published_at.is_not(None),
                AgentVersion.disabled.is_(False),
                or_(
                    AgentVersion.id == AgentDefinition.published_version,
                    AgentVersion.id.in_(pinned),
                ),
            )
            .order_by(AgentVersion.id)
        )
    ).all()
    current = (
        await session.execute(
            select(Skill.id, Skill.revision, Skill.name, Skill.description)
            .where(Skill.enabled.is_(True))
            .order_by(Skill.name)
        )
    ).all()
    revisions = {s.revision for s in current}
    revisions.update(s["revision"] for a in agents for s in a.skills or [])
    # Only read public metadata. Do not fetch skill files or agent prompts.
    modes = {
        (key, rev): (invocation or {}, title)
        for key, rev, invocation, title in await session.execute(
            select(
                Skill.id,
                SkillRevision.id,
                SkillRevision.definition["invocation"],
                SKILL_TITLE,
            )
            .join(
                SkillRevision,
                Skill.name == SkillRevision.definition["name"].as_string(),
            )
            .where(
                Skill.enabled.is_(True),
                SkillRevision.id.in_(revisions),
                published_revision(),
            )
        )
    }

    servers = await owned_servers(
        session, owner, {g["id"] for a in agents for g in a.mcps or []}, lock=False
    )

    def tool_names(binding: dict) -> list[str] | None:
        server = servers.get(binding["id"])
        if (
            not server
            or not binding.get("catalog_revision")
            or connection_grant(server) != binding
        ):
            return None
        return [spec["remote"] for spec in (server.last_probe or {})["tools"]]

    def hint(key, rev, name, description):
        flags, title = modes.get((key, rev), (None, None))
        mode: Literal["automatic", "manual", "unavailable"] = "unavailable"
        if flags is not None:
            if flags.get("modelInvocable", True):
                mode = "automatic"
            elif flags.get("userInvocable", True):
                mode = "manual"
        return SkillHint(
            id=key,
            revision=rev,
            name=name,
            title=title,
            description=description[:300],
            mode=mode,
        )

    from .workflow_subflows import reusable

    return WorkflowResources(
        subflows=await reusable(session, owner, draft.id),
        agents=[
            AgentResources(
                agent_id=a.agent_id,
                version_id=a.id,
                connections={item["name"]: tool_names(item) for item in a.mcps or []},
                skills=[
                    hint(s["id"], s["revision"], s["name"], s["description"])
                    for s in a.skills or []
                ],
            )
            for a in agents
        ],
        skills=[hint(s.id, s.revision, s.name, s.description) for s in current],
        tools={
            key: _hint(spec, tool.parameters)
            for key, (tool, _, spec) in (
                await workflow_tools.catalog(session, owner)
            ).items()
        },
    )
