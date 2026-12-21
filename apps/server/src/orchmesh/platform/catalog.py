"""Agent drafts, immutable publication and owner-scoped durable user context."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import Subquery, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentComment,
    AgentDefinition,
    AgentVersion,
    Knowledge,
    Memory,
    Preference,
    Task,
    TaskInput,
    User,
)
from .mcp import McpBinding, agent_mcp_choices, freeze_agent_mcps

# Shared by the complete API definition and partial edits from an authoring tool.
AgentName = Annotated[str, Field(min_length=1, max_length=120)]
AgentDescription = Annotated[str, Field(max_length=2000)]
AgentInstructions = Annotated[str, Field(min_length=1, max_length=32000)]
Capability = Literal["collaboration", "execution", "web"]
MAX_BINDINGS = 50
Keywords = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=20)]
PageOffset = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]
SUMMARY_LENGTH = 240


class SkillBinding(BaseModel):
    id: str
    revision: str


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: AgentName
    description: AgentDescription = ""
    instructions: AgentInstructions
    tools: list[Capability] = Field(default_factory=lambda: ["execution", "web"])
    knowledge_ids: list[str] = Field(default_factory=list)
    skills: list[SkillBinding] = Field(default_factory=list, max_length=MAX_BINDINGS)
    mcps: list[McpBinding] = Field(default_factory=list, max_length=MAX_BINDINGS)


class MemorySettings(BaseModel):
    enabled: bool


class Publication(BaseModel):
    confirm: bool


class CommentBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ContextBody(BaseModel):
    content: str = Field(min_length=1, max_length=32000)
    title: str = Field(default="", max_length=255)
    enabled: bool = True
    agent_id: str | None = None


def page_info(total: int, limit: int, offset: int) -> dict:
    end = offset + limit
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": end < total,
        "next_offset": end if end < total else None,
    }


async def search_catalog(
    session: AsyncSession,
    catalog: Subquery,
    query: str,
    limit: int,
    offset: int,
    *,
    match_id: bool = False,
) -> tuple[list[dict], dict]:
    """Page an already permission-scoped projection, never the source definitions."""
    key, name, description = catalog.c.id, catalog.c.name, catalog.c.description
    fields = (name, description, key) if match_id else (name, description)
    filters = [
        or_(*(field.icontains(term, autoescape=True) for field in fields))
        for term in query.split()
    ]
    total = await session.scalar(
        select(func.count()).select_from(catalog).where(*filters)
    )
    priority = case((key == query, 0), (func.lower(name) == query.lower(), 1), else_=2)
    # Search full descriptions but only return bounded excerpts to the worker.
    columns = [c for c in catalog.c if c.key != "description"]
    rows = await session.execute(
        select(
            *columns, func.substr(description, 1, SUMMARY_LENGTH).label("description")
        )
        .where(*filters)
        .order_by(priority, name, key)
        .limit(limit)
        .offset(offset)
    )
    items = [dict(item) for item in rows.mappings()]
    return items, page_info(total or 0, limit, offset)


async def published_agent_catalog(
    session: AsyncSession, query: str, limit: int, offset: int
) -> dict:
    """Public summaries come from the callable version, never an edited draft."""
    catalog = (
        select(
            AgentDefinition.id,
            AgentVersion.id.label("version_id"),
            func.coalesce(AgentVersion.definition["name"].as_string(), "Agent").label(
                "name"
            ),
            func.coalesce(AgentVersion.definition["description"].as_string(), "").label(
                "description"
            ),
        )
        .join(
            AgentVersion,
            (AgentVersion.id == AgentDefinition.published_version)
            & (AgentVersion.agent_id == AgentDefinition.id),
        )
        .where(AgentDefinition.archived.is_(False))
        .subquery()
    )
    agents, page = await search_catalog(
        session, catalog, query, limit, offset, match_id=True
    )
    return {"source": "published_agent_catalog", **page, "agents": agents}


async def freeze_definition(session, agent):
    definition = Definition.model_validate(agent.draft)
    frozen = definition.model_dump()
    frozen["mcps"] = await freeze_agent_mcps(session, agent.owner_id, frozen["mcps"])
    from .skills import freeze_skills

    try:
        frozen["skills"] = await freeze_skills(session, frozen["skills"])
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    frozen["knowledge"] = []
    for identifier in definition.knowledge_ids:
        item = await session.get(Knowledge, identifier)
        if not item or item.owner_id != agent.owner_id:
            raise HTTPException(422, "Knowledge must belong to the author")
        frozen["knowledge"].append({"title": item.title, "content": item.content})
    return frozen


def definition_with_resource_defaults(
    definition: dict[str, object],
) -> dict[str, object]:
    """Missing optional resources and explicitly empty resources behave alike."""
    return {
        "knowledge_ids": [],
        "knowledge": [],
        "skills": [],
        "mcps": [],
        **definition,
    }


async def draft_publication_state(
    session: AsyncSession, agent: AgentDefinition
) -> dict[str, bool | str | None]:
    """Compare the same effective definition that trial and publication use."""
    try:
        current = await freeze_definition(session, agent)
    except HTTPException as error:
        if error.status_code != 422:
            raise
        return {
            "has_unpublished_changes": True,
            "draft_error": (
                "草稿中的资料、技能或 MCP 不可用，请在编辑页检查并重新选择。"
            ),
        }
    except ValidationError:
        return {
            "has_unpublished_changes": True,
            "draft_error": "草稿内容不完整，请重新编辑并保存。",
        }
    if not agent.published_version:
        return {"has_unpublished_changes": True, "draft_error": None}
    published = await session.get(AgentVersion, agent.published_version)
    if published is None:
        return {
            "has_unpublished_changes": True,
            "draft_error": None,
        }
    return {
        "has_unpublished_changes": definition_with_resource_defaults(current)
        != definition_with_resource_defaults(published.definition),
        "draft_error": None,
    }


def router(auth, db):
    api = APIRouter(prefix="/api", tags=["platform"])

    def export(agent):
        return {
            "id": agent.id,
            "owner_id": str(agent.owner_id),
            "name": agent.name,
            "description": agent.description,
            "published_version": agent.published_version,
            "archived": agent.archived,
            "draft": agent.draft,
        }

    async def export_draft(session, agent):
        return {**export(agent), **await draft_publication_state(session, agent)}

    async def editable(session, identifier, user):
        agent = await session.get(AgentDefinition, identifier)
        if not agent or (agent.owner_id != user.id and not user.is_superuser):
            raise HTTPException(404, "Agent not found")
        return agent

    @api.get("/agents")
    async def listing(
        user: Annotated[User, Depends(auth.current_user)], mine: bool = False
    ) -> list[dict]:
        async with db.sessions() as session:
            query = select(AgentDefinition).where(AgentDefinition.archived.is_(False))
            query = (
                query.where(AgentDefinition.owner_id == user.id)
                if mine
                else query.where(AgentDefinition.published_version.is_not(None))
            )
            values = (await session.scalars(query)).all()
            result = []
            for agent in values:
                if mine:
                    value = await export_draft(session, agent)
                else:
                    version = await session.get(AgentVersion, agent.published_version)
                    if version is None:
                        continue
                    value = {
                        **export(agent),
                        "draft": version.definition,
                        "name": version.definition["name"],
                        "description": version.definition.get("description", ""),
                        "has_unpublished_changes": False,
                        "draft_error": None,
                    }
                result.append(value)
            return result

    @api.get("/agents/{agent_id}")
    async def detail(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions() as session:
            return await export_draft(session, await editable(session, agent_id, user))

    @api.get("/agents/{agent_id}/knowledge")
    async def agent_knowledge(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        async with db.sessions() as session:
            agent = await editable(session, agent_id, user)
            items = (
                await session.scalars(
                    select(Knowledge).where(Knowledge.owner_id == agent.owner_id)
                )
            ).all()
            return [
                {
                    "id": item.id,
                    "title": item.title,
                    "content": item.content,
                    "enabled": True,
                    "agent_id": item.agent_id,
                }
                for item in items
            ]

    @api.get("/agents/{agent_id}/mcp")
    async def agent_mcps(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        async with db.sessions() as session:
            agent = await editable(session, agent_id, user)
            return await agent_mcp_choices(session, agent.owner_id)

    @api.post("/agents", status_code=201)
    async def create(
        body: Definition, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            from .skills import freeze_skills

            try:
                await freeze_skills(session, [b.model_dump() for b in body.skills])
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            await freeze_agent_mcps(
                session, user.id, [b.model_dump() for b in body.mcps]
            )
            agent = AgentDefinition(
                owner_id=user.id,
                name=body.name,
                description=body.description,
                draft=body.model_dump(),
            )
            session.add(agent)
            await session.flush()
            result = await export_draft(session, agent)
        return result

    @api.put("/agents/{agent_id}")
    async def edit(
        agent_id: str,
        body: Definition,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user)
            from .skills import freeze_skills

            try:
                await freeze_skills(session, [b.model_dump() for b in body.skills])
            except ValueError as e:
                raise HTTPException(422, str(e)) from None
            await freeze_agent_mcps(
                session, agent.owner_id, [b.model_dump() for b in body.mcps]
            )
            for identifier in body.knowledge_ids:
                item = await session.get(Knowledge, identifier)
                if not item or item.owner_id != agent.owner_id:
                    raise HTTPException(422, "只能添加此智能体所属用户的知识。")
            agent.name, agent.description, agent.draft = (
                body.name,
                body.description,
                body.model_dump(),
            )
            result = await export_draft(session, agent)
        return result

    @api.post("/agents/{agent_id}/publish")
    async def publish(
        agent_id: str,
        body: Publication,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        if body.confirm is not True:
            raise HTTPException(422, "请确认发布后再继续。")
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user)
            frozen = await freeze_definition(session, agent)
            trials = (
                await session.scalars(
                    select(Task)
                    .join(TaskInput, TaskInput.task_id == Task.id)
                    .where(
                        TaskInput.execution_spec["agent_id"].as_string()
                        == "draft:" + agent.id,
                        Task.owner_id == agent.owner_id,
                        Task.outcome == "succeeded",
                    )
                )
            ).all()
            if not any(
                definition_with_resource_defaults(trial.definition)
                == definition_with_resource_defaults(frozen)
                for trial in trials
            ):
                raise HTTPException(409, "请先完成一次当前草稿的试运行，再发布。")
            version = AgentVersion(
                id=str(uuid.uuid4()), agent_id=agent.id, definition=frozen
            )
            session.add(version)
            agent.published_version = version.id
            await session.flush()
            result = await export_draft(session, agent)
        return result

    @api.delete("/agents/{agent_id}")
    async def archive(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user)
            agent.archived = True
        return {"status": "archived"}

    @api.get("/agents/{agent_id}/comments")
    async def comments(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        async with db.sessions() as session:
            agent = await session.get(AgentDefinition, agent_id)
            if not agent or not agent.published_version:
                raise HTTPException(404, "Published agent not found")
            rows = (
                await session.scalars(
                    select(AgentComment).where(AgentComment.agent_id == agent_id)
                )
            ).all()
        return [
            {"id": row.id, "text": row.text, "owner_id": str(row.owner_id)}
            for row in rows
        ]

    @api.post("/agents/{agent_id}/comments", status_code=201)
    async def comment(
        agent_id: str,
        body: CommentBody,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await session.get(AgentDefinition, agent_id)
            if not agent or not agent.published_version:
                raise HTTPException(404, "Published agent not found")
            row = AgentComment(agent_id=agent_id, owner_id=user.id, text=body.text)
            session.add(row)
        return {"id": row.id}

    @api.get("/memory-settings")
    async def memory_settings(
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions() as session:
            preference = await session.get(Preference, user.id)
            return {"enabled": preference.memory_enabled if preference else True}

    @api.put("/memory-settings")
    async def set_memory_settings(
        body: MemorySettings, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            preference = await session.get(Preference, user.id)
            if preference is None:
                session.add(Preference(owner_id=user.id, memory_enabled=body.enabled))
            else:
                preference.memory_enabled = body.enabled
        return {"enabled": body.enabled}

    @api.get("/context/{kind}")
    async def context(
        kind: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        model = (
            Memory if kind == "memory" else Knowledge if kind == "knowledge" else None
        )
        if model is None:
            raise HTTPException(404, "Context collection not found")
        async with db.sessions() as session:
            rows = (
                await session.scalars(select(model).where(model.owner_id == user.id))
            ).all()
        return [
            {
                "id": row.id,
                "content": row.content,
                "agent_id": row.agent_id,
                "enabled": getattr(row, "enabled", True),
                "title": getattr(row, "title", ""),
            }
            for row in rows
        ]

    @api.post("/context/{kind}", status_code=201)
    async def add_context(
        kind: str, body: ContextBody, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        if kind not in ("memory", "knowledge"):
            raise HTTPException(404, "Context collection not found")
        async with db.sessions.begin() as session:
            if body.agent_id:
                agent = await session.get(AgentDefinition, body.agent_id)
                if not agent or (
                    agent.owner_id != user.id and not agent.published_version
                ):
                    raise HTTPException(404, "Agent not found")
            values = {
                "owner_id": user.id,
                "agent_id": body.agent_id,
                "content": body.content,
            }
            row = (
                Memory(**values, enabled=body.enabled)
                if kind == "memory"
                else Knowledge(**values, title=body.title)
            )
            session.add(row)
        return {"id": row.id}

    @api.put("/context/{kind}/{identifier}")
    async def edit_context(
        kind: str,
        identifier: str,
        body: ContextBody,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        model = (
            Memory if kind == "memory" else Knowledge if kind == "knowledge" else None
        )
        if model is None:
            raise HTTPException(404, "Context collection not found")
        async with db.sessions.begin() as session:
            row = await session.get(model, identifier)
            if not row or row.owner_id != user.id:
                raise HTTPException(404, "Context not found")
            row.content = body.content
            if kind == "memory":
                row.enabled = body.enabled
            else:
                row.title = body.title
        return {"id": row.id}

    @api.delete("/context/{kind}/{identifier}")
    async def delete_context(
        kind: str, identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        model = (
            Memory if kind == "memory" else Knowledge if kind == "knowledge" else None
        )
        if model is None:
            raise HTTPException(404, "Context collection not found")
        async with db.sessions.begin() as session:
            row = await session.get(model, identifier)
            if not row or row.owner_id != user.id:
                raise HTTPException(404, "Context not found")
            if kind == "knowledge":
                agents = (
                    await session.scalars(
                        select(AgentDefinition)
                        .where(
                            AgentDefinition.owner_id == user.id,
                            AgentDefinition.archived.is_(False),
                        )
                        .order_by(AgentDefinition.name, AgentDefinition.id)
                    )
                ).all()
                used_by = [
                    f"“{agent.name}”（{agent.id[:8]}）"
                    for agent in agents
                    if identifier in agent.draft.get("knowledge_ids", [])
                ]
                if used_by:
                    raise HTTPException(
                        409,
                        f"此资料仍被以下智能体草稿使用：{'、'.join(used_by)}。"
                        "请先到对应智能体中移除此资料，再删除。",
                    )
            await session.delete(row)
        return {"status": "deleted"}

    return api
