"""Authoring tools owned by a default assistant conversation."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import HTTPException
from pydantic import MISSING, Field
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_core import to_jsonable_python
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, Conversation, Knowledge, Task
from . import skill_tools
from .authoring import agent_author
from .catalog import (
    MAX_BINDINGS,
    SUMMARY_LENGTH,
    AgentDescription,
    AgentInstructions,
    AgentName,
    Capability,
    Definition,
    Keywords,
    PageOffset,
    PageSize,
    SkillBinding,
    page_info,
    search_catalog,
)
from .coordination import authorized
from .dependencies import RunDeps, local_write, operation_key
from .mcp import McpBinding, agent_mcp_choices, freeze_agent_mcps
from .skill_authoring import save_from_task
from .skills import freeze_skills
from .tool_errors import PlatformToolError, validate_tool_arguments


class SkillRef(SkillBinding, extra="forbid", strict=True):
    """Bind exactly the public revision selected by the author."""


class McpRef(McpBinding, extra="forbid", strict=True):
    """Use an owned connection ID. Credentials stay on the platform."""


Identifier = Annotated[str, Field(min_length=1, max_length=64)]
SkillRefs = Annotated[list[SkillRef], Field(max_length=MAX_BINDINGS)]
McpRefs = Annotated[list[McpRef], Field(max_length=MAX_BINDINGS)]


def register(group: FunctionToolset[RunDeps]) -> None:
    group.add_function(list_mcp_servers)
    group.add_function(inspect_skill)
    group.add_function(list_agent_drafts)
    group.add_function(find_skill)
    group.add_function(save_agent_draft)


@asynccontextmanager
async def author_session(
    ctx: RunContext[RunDeps],
) -> AsyncIterator[tuple[AsyncSession, Task]]:
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        conversation = await session.get(Conversation, task.conversation_id)
        if not agent_author(task, conversation):
            raise PlatformToolError(
                "AUTHORING_UNAVAILABLE",
                "Draft authoring unavailable. Use your default OrchMesh conversation.",
            )
        yield session, task


async def find_skill(
    ctx: RunContext[RunDeps],
    scope: skill_tools.Scope = "catalog",
    query: Keywords = "",
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 5,
    offset: PageOffset = 0,
):
    """Search public Skill metadata by keywords, or browse with an empty query.

    Use scope=mine for personal Skills and drafts, scope=current for this task.
    Preview a public result with inspect_skill(id, scope=catalog). Bind by id
    and revision. Searching never installs, registers or loads a Skill.
    """
    async with author_session(ctx) as (session, task):
        return await skill_tools.search(session, task, scope, query, limit, offset)


async def inspect_skill(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    name: Annotated[str, Field(min_length=1, max_length=128)] | MISSING = MISSING,
    scope: skill_tools.Scope = "mine",
    content_offset: PageOffset = 0,
    file_offset: PageOffset = 0,
):
    """Preview instructions and resource names without loading the Skill.

    Supply id or an exact name. If both are given they must match the same Skill.
    Use current for a frozen version or catalog for a public result.
    Continue long previews with next_content_offset or next_file_offset.
    """
    async with author_session(ctx) as (session, task):
        return await skill_tools.preview(
            session,
            task,
            scope,
            None if id is MISSING else id,
            None if name is MISSING else name,
            content_offset,
            file_offset,
        )


async def list_agent_drafts(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    query: Keywords = "",
    limit: PageSize = 5,
    offset: PageOffset = 0,
):
    """Find draft summaries. Supply id alone to read a full draft before editing."""
    async with author_session(ctx) as (session, task):
        owned = (
            AgentDefinition.owner_id == task.owner_id,
            AgentDefinition.archived.is_(False),
        )
        if id is not MISSING:
            draft = await session.scalar(
                select(AgentDefinition.draft).where(*owned, AgentDefinition.id == id)
            )
            return {"agents": [] if draft is None else [{"id": id, "draft": draft}]}
        catalog = (
            select(
                AgentDefinition.id, AgentDefinition.name, AgentDefinition.description
            )
            .where(*owned)
            .subquery()
        )
        agents, page = await search_catalog(
            session, catalog, query, limit, offset, match_id=True
        )
        return {**page, "agents": agents}


async def list_mcp_servers(
    ctx: RunContext[RunDeps],
    query: Keywords = "",
    limit: PageSize = 5,
    offset: PageOffset = 0,
):
    """List owned MCP binding IDs and up to five probed tools per connection.

    Narrow by query. Publishing shares selected connections. orchmesh_enabled
    controls only the main assistant.
    """
    # Keep an authoring lookup from putting an entire deferred catalog back
    # into the model context. The connection editor retains the full probe.
    async with author_session(ctx) as (session, task):
        choices = await agent_mcp_choices(session, task.owner_id)
    terms = query.casefold().split()
    selected = []
    total = 0
    for choice in choices:
        matches = [
            t
            for t in choice["tools"]
            if all(
                term in (t["name"] + " " + t["description"]).casefold()
                for term in terms
            )
        ]
        if terms and not matches:
            if query != choice["id"] and not all(
                t in choice["name"].casefold() for t in terms
            ):
                continue
            matches = choice["tools"]
        total += 1
        if total <= offset or len(selected) >= limit:
            continue
        selected.append(
            {
                **choice,
                "tool_count": len(choice["tools"]),
                "has_more": len(matches) > 5,
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"][:SUMMARY_LENGTH],
                    }
                    for t in matches[:5]
                ],
            }
        )
    return {**page_info(total, limit, offset), "mcps": selected}


def _supplied(**fields) -> dict:
    # Omission preserves a binding. An empty list explicitly clears it.
    return to_jsonable_python({k: v for k, v in fields.items() if v is not MISSING})


async def save_skill_draft(
    ctx: RunContext[RunDeps],
    path: Annotated[str, Field(min_length=1, max_length=4096)],
    id: Identifier | MISSING = MISSING,
    version: Annotated[int, Field(strict=True, ge=1)] | MISSING = MISSING,
):
    """Save a complete /workspace/ directory as the user's private Skill draft.

    Write SKILL.md and resources first. For updates copy both id and version
    from inspect_skill(scope=mine). The user submits for review in the UI.
    This never publishes and leaves pending submissions frozen.
    """
    return await save_from_task(
        ctx.deps.app,
        ctx.deps.turn.token,
        _supplied(path=path, id=id, version=version),
        operation_key(ctx),
    )


async def save_agent_draft(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    name: AgentName | MISSING = MISSING,
    description: AgentDescription | MISSING = MISSING,
    instructions: AgentInstructions | MISSING = MISSING,
    tools: list[Capability] | MISSING = MISSING,
    skills: SkillRefs | MISSING = MISSING,
    knowledge_ids: list[str] | MISSING = MISSING,
    mcps: McpRefs | MISSING = MISSING,
):
    """Save an editable agent draft. Publication requires user confirmation.

    Create with name and instructions. The default tools are execution and web.
    To edit, copy id from list_agent_drafts and supply only changed fields.
    Omitted fields retain their values. Use [] to clear bindings. Bind MCP
    connections by id from list_mcp_servers. Publishing shares these connections.
    """
    args = _supplied(
        id=id,
        name=name,
        description=description,
        instructions=instructions,
        tools=tools,
        skills=skills,
        knowledge_ids=knowledge_ids,
        mcps=mcps,
    )
    async with author_session(ctx) as (session, task):
        return await local_write(session, task, ctx, args, _save_agent)


async def _save_agent(session: AsyncSession, task: Task, args: dict, key: str) -> dict:
    identifier = args.get("id") or str(uuid.uuid5(uuid.NAMESPACE_URL, key))
    agent = await session.get(
        AgentDefinition,
        identifier,
        with_for_update=True,
        populate_existing=True,
    )
    if args.get("id") and agent is None:
        raise PlatformToolError(
            "AGENT_DRAFT_NOT_FOUND",
            "Draft not found. Copy an id from list_agent_drafts. "
            "Omit id only to create a new agent.",
        )
    if agent and (agent.owner_id != task.owner_id or agent.archived):
        raise PlatformToolError(
            "AGENT_DRAFT_UNAVAILABLE",
            "Draft ownership mismatch or archived draft. "
            "Use an editable id from list_agent_drafts.",
        )
    definition = validate_tool_arguments(
        Definition,
        {
            **(agent.draft if agent else {}),
            **{k: v for k, v in args.items() if k != "id"},
        },
    ).model_dump()
    try:
        await freeze_skills(session, definition["skills"])
    except ValueError:
        raise PlatformToolError(
            "SKILL_BINDING_UNAVAILABLE",
            "Skill binding unavailable. Use find_skill and "
            "inspect_skill(scope=catalog) to check id and revision.",
        ) from None
    try:
        await freeze_agent_mcps(session, task.owner_id, definition["mcps"])
    except HTTPException as error:
        if error.status_code != 422:
            raise
        raise PlatformToolError(
            "MCP_BINDING_UNAVAILABLE",
            "MCP binding unavailable. Copy owned connection IDs "
            "from list_mcp_servers. The OrchMesh switch does not "
            "control other agents' bindings.",
        ) from None
    for knowledge_id in definition["knowledge_ids"]:
        knowledge = await session.get(Knowledge, knowledge_id)
        if not knowledge or knowledge.owner_id != task.owner_id:
            raise PlatformToolError(
                "KNOWLEDGE_UNAVAILABLE",
                "Knowledge must belong to the author. "
                "Check the selected knowledge_ids.",
            )
    if agent is None:
        agent = AgentDefinition(
            id=identifier, owner_id=task.owner_id, name=definition["name"]
        )
        session.add(agent)
    agent.name, agent.description, agent.draft = (
        definition["name"],
        definition["description"],
        definition,
    )
    return {
        "kind": "orchmesh.agent-draft",
        "draft_id": identifier,
        "status": "draft",
        "definition": definition,
    }
