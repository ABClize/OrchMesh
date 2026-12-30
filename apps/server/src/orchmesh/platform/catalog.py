"""Agent drafts, immutable publication and owner-scoped durable user context."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, StringConstraints, ValidationError
from sqlalchemy import Subquery, case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentComment,
    AgentDefinition,
    AgentMcpAccess,
    AgentVersion,
    Knowledge,
    Memory,
    Preference,
    User,
)
from . import preferences
from .admission import TrialRequest, TrialStarted, admit_trial
from .delivery import available_deliveries
from .mcp import McpConsent, agent_mcp_choices, personal_access, revoke_personal_access
from .publication import (
    AgentDraftInput,
    EditDraft,
    Publication,
    RevisionCheck,
    active_agent,
    check_revision,
    freeze_definition,
    live_version,
    publish_candidate,
    save_draft,
    trial_previews,
)
from .revocation import stop_affected

Keywords = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=20)]
PageOffset = Annotated[int, Field(strict=True, ge=0, le=2**31 - 1)]
SUMMARY_LENGTH = 240


class MemorySettings(BaseModel):
    enabled: bool


class CommentBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class ContextBody(BaseModel):
    content: str = Field(min_length=1, max_length=32000)
    title: str = Field(default="", max_length=255)
    enabled: bool = True
    agent_id: str | None = None

    def memory_content(self) -> str:
        try:
            return preferences.normalize(self.content)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None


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
            func.coalesce(
                AgentVersion.definition["shareable"].as_boolean(), False
            ).label("shareable"),
            AgentVersion.definition["tools"].label("tools"),
            AgentVersion.definition["mcps"].label("mcps"),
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
    for agent in agents:
        agent["deliveries"] = available_deliveries(
            agent.pop("tools"), agent.pop("mcps")
        )
    return {"source": "published_agent_catalog", **page, "agents": agents}


async def export_draft(
    session: AsyncSession, agent: AgentDefinition, *, detail: bool = False
) -> dict:
    error = None
    frozen = None
    try:
        frozen = await freeze_definition(session, agent, lock=False)
    except HTTPException as exc:
        if exc.status_code != 422:
            raise
        error = "草稿中的资料、技能或 MCP 不可用，请在编辑页检查并重新选择。"
    except ValidationError:
        error = "草稿内容不完整，请重新编辑并保存。"
    published = (
        await session.get(AgentVersion, agent.published_version)
        if agent.published_version
        else None
    )
    changed = (
        not published
        or published.agent_id != agent.id
        or frozen != published.definition
    )
    result = {
        "id": agent.id,
        "owner_id": str(agent.owner_id),
        "name": agent.name,
        "description": agent.description,
        "draft": agent.draft,
        "archived": agent.archived,
        "revision": agent.revision,
        "published_version": agent.published_version,
        "candidate_version": agent.candidate_version,
        "has_unpublished_changes": changed,
        "draft_error": error,
    }
    if detail:
        candidate = (
            await session.get(AgentVersion, agent.candidate_version)
            if agent.candidate_version
            else None
        )
        current = (
            candidate
            and candidate.agent_id == agent.id
            and candidate.definition == frozen
        )
        result["successful_trials"] = (
            await trial_previews(session, agent) if current else []
        )
        result["published_has_mcp"] = bool(
            published
            and published.agent_id == agent.id
            and published.definition.get("mcps")
        )
        result["mcp_names"] = [b["name"] for b in frozen["mcps"]] if frozen else []
    return result


def router(auth, manager):
    db = manager.db
    api = APIRouter(prefix="/api", tags=["platform"])

    async def editable(session, identifier, user, *, write=False, owner_only=False):
        query = select(AgentDefinition).where(
            AgentDefinition.id == identifier, AgentDefinition.archived.is_(False)
        )
        if owner_only or not user.is_superuser:
            query = query.where(AgentDefinition.owner_id == user.id)
        agent = await session.scalar(query.with_for_update() if write else query)
        if not agent:
            raise HTTPException(404, "Agent not found")
        return agent

    @api.get("/agents")
    async def listing(
        user: Annotated[User, Depends(auth.current_user)], mine: bool = False
    ) -> list[dict]:
        async with db.sessions() as session:
            if mine:
                agents = await session.scalars(
                    select(AgentDefinition).where(
                        AgentDefinition.owner_id == user.id,
                        AgentDefinition.archived.is_(False),
                    )
                )
                return [await export_draft(session, agent) for agent in agents]
            rows = await session.execute(
                select(
                    AgentDefinition.id,
                    AgentVersion.id.label("published_version"),
                    AgentDefinition.owner_id,
                    AgentVersion.definition["mcps"].label("mcps"),
                    AgentVersion.definition["name"].as_string().label("name"),
                    AgentVersion.definition["description"]
                    .as_string()
                    .label("description"),
                    AgentVersion.definition["tools"].label("tools"),
                    AgentVersion.definition["shareable"]
                    .as_boolean()
                    .label("shareable"),
                )
                .join(
                    AgentVersion,
                    (AgentDefinition.published_version == AgentVersion.id)
                    & (AgentVersion.agent_id == AgentDefinition.id),
                )
                .where(AgentDefinition.archived.is_(False))
            )
            result = []
            for row in rows.mappings():
                item = dict(row)
                owner, mcps = item.pop("owner_id"), item.pop("mcps")
                if mcps:
                    item["mcp_count"] = len(mcps)
                    item["requires_mcp"] = user.id != owner
                result.append(item)
            return result

    async def consent_target(session, owner, agent_id, version_id, *, write=False):
        from ..storage import WorkflowVersion

        # Lock in publication order. Historical grants are limited to the
        # caller's active flow, never an arbitrary unpublished draft.
        definitions = (
            (
                await session.scalars(
                    select(WorkflowVersion.definition["nodes"])
                    .where(
                        WorkflowVersion.owner_id == owner,
                        WorkflowVersion.current.is_(True),
                    )
                    .order_by(WorkflowVersion.id)
                    .with_for_update(read=True)
                )
            )
            if version_id
            else ()
        )
        agent = await active_agent(session, agent_id, write=write)
        if not version_id or version_id == agent.published_version:
            return agent, await live_version(session, agent, agent.published_version)
        if any(
            node.get("binding") == {"agent_id": agent.id, "version_id": version_id}
            for nodes in definitions
            for node in nodes
        ):
            version = await session.get(AgentVersion, version_id)
            if version and not version.disabled and version.agent_id == agent.id:
                return agent, version
        raise HTTPException(409, "版本不可用，请重新核对授权。")

    @api.get("/agents/{agent_id}/mcp-access")
    async def preview_access(
        agent_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        version_id: str | None = None,
    ) -> dict:
        async with db.sessions.begin() as session:
            agent, version = await consent_target(
                session, user.id, agent_id, version_id
            )
            return await personal_access(
                session, manager.settings, agent, version, user.id
            )

    @api.put("/agents/{agent_id}/mcp-access")
    async def grant_access(
        agent_id: str,
        body: McpConsent,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent, version = await consent_target(
                session, user.id, agent_id, body.version_id, write=True
            )
            return await personal_access(
                session, manager.settings, agent, version, user.id, body
            )

    @api.delete("/agents/{agent_id}/mcp-access")
    async def revoke_access(
        agent_id: str,
        grant_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        emergency: bool = False,
    ) -> dict:
        async with db.sessions.begin() as session:
            access = await session.scalar(
                select(AgentMcpAccess)
                .where(
                    AgentMcpAccess.owner_id == user.id,
                    AgentMcpAccess.agent_id == agent_id,
                    AgentMcpAccess.grant_id == grant_id,
                )
                .with_for_update()
            )
            if not access or access.grant_id != grant_id:
                raise HTTPException(409, "授权已变化，请刷新。")
            revoke_personal_access(access)
            stopping = 0
            if emergency:
                stopping = await stop_affected(
                    session,
                    manager,
                    lambda task: (
                        (
                            task.agent_id == agent_id
                            and task.inputs.execution_spec.get("mcp_access_id")
                            == grant_id
                        )
                        or any(
                            b["agent_id"] == agent_id
                            and b.get("mcp_access_id") == grant_id
                            for b in task.all_workflow_grants
                        )
                    ),
                    owner=user.id,
                )
            return {"granted": False, "stopping": stopping}

    @api.get("/agents/{agent_id}")
    async def detail(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions() as session:
            agent = await editable(session, agent_id, user)
            return await export_draft(session, agent, detail=agent.owner_id == user.id)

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
        body: AgentDraftInput, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await save_draft(session, user.id, body)
            return await export_draft(session, agent)

    @api.put("/agents/{agent_id}")
    async def edit(
        agent_id: str,
        body: EditDraft,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user, write=True)
            await save_draft(
                session, agent.owner_id, body, agent, body.expected_revision
            )
            return await export_draft(session, agent)

    @api.post("/agents/{agent_id}/trials", status_code=201)
    async def trial(
        agent_id: str,
        body: TrialRequest,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> TrialStarted:
        return await admit_trial(manager, user.id, agent_id, body)

    @api.post("/agents/{agent_id}/publish")
    async def publish(
        agent_id: str,
        body: Publication,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user, write=True, owner_only=True)
            await publish_candidate(session, agent, body)
            return await export_draft(session, agent)

    @api.post("/agents/{agent_id}/unpublish")
    async def unpublish(
        agent_id: str,
        body: RevisionCheck,
        user: Annotated[User, Depends(auth.current_user)],
        emergency: bool = False,
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user, write=True)
            check_revision(agent, body.expected_revision)
            if not agent.published_version and not emergency:
                raise HTTPException(409, "该智能体尚未上线。")
            agent.withdraw()
            result = await export_draft(session, agent)
            if emergency:
                # Disable previous releases too. A later publication cannot
                # reactivate an unsafe version pinned in a different workflow.
                await session.execute(
                    update(AgentVersion)
                    .where(AgentVersion.agent_id == agent.id)
                    .values(disabled=True)
                )
                result["stopping"] = await stop_affected(
                    session,
                    manager,
                    lambda task: (
                        task.agent_id == agent.id
                        or any(
                            b["agent_id"] == agent.id for b in task.all_workflow_grants
                        )
                    ),
                    owner=None,
                )
            return result

    @api.delete("/agents/{agent_id}")
    async def archive(
        agent_id: str,
        expected_revision: Annotated[int, Query(ge=1)],
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            agent = await editable(session, agent_id, user, write=True)
            check_revision(agent, expected_revision)
            agent.withdraw(archive=True)
        return {"status": "archived"}

    @api.get("/agents/{agent_id}/comments")
    async def comments(
        agent_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        async with db.sessions() as session:
            agent = await session.get(AgentDefinition, agent_id)
            if not agent or agent.archived or not agent.published_version:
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
            if not agent or agent.archived or not agent.published_version:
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
            await preferences.lock_owner(session, user.id)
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
            if kind == "memory":
                content = body.memory_content()
                await preferences.lock_owner(session, user.id)
                existing = await preferences.matching(
                    session, user.id, body.agent_id or None, content
                )
                if existing is not None:
                    if existing.enabled != body.enabled:
                        raise HTTPException(
                            409, "该记忆已存在，请直接修改原条目的状态。"
                        )
                    return {"id": existing.id}
                row = Memory(
                    owner_id=user.id,
                    agent_id=body.agent_id or None,
                    content=content,
                    enabled=body.enabled,
                )
            else:
                row = Knowledge(
                    owner_id=user.id,
                    agent_id=body.agent_id,
                    content=body.content,
                    title=body.title,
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
            if kind == "memory":
                await preferences.lock_owner(session, user.id)
            row = await session.get(model, identifier)
            if not row or row.owner_id != user.id:
                raise HTTPException(404, "Context not found")
            if isinstance(row, Memory):
                # Preserve legacy entries verbatim when the user toggles them.
                if body.content != row.content:
                    content = body.memory_content()
                    existing = await preferences.matching(
                        session, user.id, row.agent_id, content
                    )
                    if existing is not None and existing.id != row.id:
                        raise HTTPException(409, "相同范围内已存在这条记忆。")
                    row.content = content
                if "enabled" in body.model_fields_set:
                    row.enabled = body.enabled
            else:
                row.content = body.content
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
            if kind == "memory":
                await preferences.lock_owner(session, user.id)
            row = await session.get(model, identifier, with_for_update=True)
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
