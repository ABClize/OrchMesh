"""Administrator management. Execution and configuration keep their existing owners."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from .storage import AgentDefinition, AgentVersion, Conversation, Skill, Task, User

FINISHED = ("completed", "failed", "stopped")


class DeleteTasks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        min_length=1, max_length=50
    )


class DeletedTasks(BaseModel):
    deleted_tasks: int


class DeleteAgents(BaseModel):
    model_config = ConfigDict(extra="forbid")
    agent_ids: list[Annotated[str, Field(min_length=1, max_length=64)]] = Field(
        min_length=1, max_length=50
    )


class DeletedAgents(BaseModel):
    deleted_agents: int


def deletion_block(task: Task, busy_roots: set[str]) -> str | None:
    if task.parent_id:
        return "子任务随主任务一起删除，请在主任务上操作。"
    if task.status not in FINISHED or task.root_id in busy_roots:
        return "任务及其子任务全部结束后才可删除；请先停止仍在执行或等待的任务。"
    return None


def search_pattern(value: str) -> str:
    return (
        "%"
        + value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        + "%"
    )


def router(auth, db, manager):
    async def administrator(user: Annotated[User, Depends(auth.current_user)]):
        if not user.is_superuser:
            raise HTTPException(403, "仅管理员可以访问管理后台。")
        return user

    api = APIRouter(
        prefix="/api/admin", tags=["admin"], dependencies=[Depends(administrator)]
    )

    @api.get("/overview")
    async def overview() -> dict:
        async with db.sessions() as session:
            counts = {}
            for key, model in (
                ("users", User),
                ("agents", AgentDefinition),
                ("skills", Skill),
                ("tasks", Task),
            ):
                statement = select(func.count()).select_from(model)
                if model is Task:
                    statement = statement.where(Task.admin_deleted_at.is_(None))
                elif model is AgentDefinition:
                    statement = statement.where(AgentDefinition.archived.is_(False))
                counts[key] = await session.scalar(statement)
            statuses = dict(
                (
                    await session.execute(
                        select(Task.status, func.count())
                        .where(Task.admin_deleted_at.is_(None))
                        .group_by(Task.status)
                    )
                ).all()
            )
        return {
            "counts": counts,
            "statuses": statuses,
            "attached_workers": len(manager.live),
        }

    @api.get("/users")
    async def users(
        offset: Annotated[int, Query(ge=0)] = 0,
        search: str = "",
        role: Literal["", "admin", "member"] = "",
        status: Literal["", "active", "inactive"] = "",
    ) -> dict:
        statement = select(User)
        if search.strip():
            statement = statement.where(
                User.email.ilike(search_pattern(search), escape="\\")
            )
        if role:
            statement = statement.where(User.is_superuser == (role == "admin"))
        if status:
            statement = statement.where(User.is_active == (status == "active"))
        async with db.sessions() as session:
            total = await session.scalar(
                select(func.count()).select_from(statement.subquery())
            )
            rows = (
                await session.scalars(
                    statement.order_by(User.email).offset(offset).limit(50)
                )
            ).all()
            return {
                "total": total,
                "items": [
                    {
                        "id": str(u.id),
                        "email": u.email,
                        "is_active": u.is_active,
                        "is_superuser": u.is_superuser,
                        "is_verified": u.is_verified,
                    }
                    for u in rows
                ],
            }

    @api.get("/tasks")
    async def tasks(
        offset: Annotated[int, Query(ge=0)] = 0,
        status: str = "",
        search: str = "",
        period: Literal["", "1", "7", "30"] = "",
        kind: Literal["", "root", "child"] = "",
        worker: Literal["", "attached"] = "",
        agent_id: str = "",
        owner_id: uuid.UUID | None = None,
    ) -> dict:
        statement = (
            select(Task, User.email, Conversation.title)
            .outerjoin(User, Task.owner_id == User.id)
            .outerjoin(Conversation, Task.conversation_id == Conversation.id)
            .where(Task.admin_deleted_at.is_(None))
        )
        if owner_id:
            statement = statement.where(Task.owner_id == owner_id)
        if status:
            statement = statement.where(Task.status == status)
        if search.strip():
            pattern = search_pattern(search)
            statement = statement.where(
                User.email.ilike(pattern, escape="\\")
                | Task.id.ilike(pattern, escape="\\")
                | Conversation.title.ilike(pattern, escape="\\")
                | Task.prompt.ilike(pattern, escape="\\")
                | Task.definition["name"].as_string().ilike(pattern, escape="\\")
            )
        if worker:
            statement = statement.where(Task.id.in_(list(manager.live)))
        if agent_id:
            statement = statement.where(
                Task.agent_id.in_([agent_id, "draft:" + agent_id])
            )
        if period:
            since = (datetime.now(UTC) - timedelta(days=int(period))).isoformat()
            statement = statement.where(Task.created_at >= since)
        if kind:
            statement = statement.where(
                Task.parent_id.is_(None)
                if kind == "root"
                else Task.parent_id.is_not(None)
            )
        async with db.sessions() as session:
            total = await session.scalar(
                select(func.count()).select_from(statement.subquery())
            )
            rows = (
                await session.execute(
                    statement.order_by(Task.created_at.desc(), Task.id)
                    .offset(offset)
                    .limit(50)
                )
            ).all()
            busy_roots = set(
                await session.scalars(
                    select(Task.root_id).where(
                        Task.root_id.in_([t.root_id for t, _, _ in rows]),
                        or_(
                            Task.status.not_in(FINISHED),
                            Task.id.in_(list(manager.live)),
                        ),
                    )
                )
            )
            return {
                "total": total,
                "items": [
                    {
                        "id": t.id,
                        "conversation_id": t.conversation_id,
                        "name": t.definition.get("name", "智能体"),
                        "title": title
                        if not t.parent_id and title and title != "新对话"
                        else t.prompt[:120],
                        "owner": email or "已删除账户",
                        "status": t.status,
                        "created_at": t.created_at,
                        "finished_at": t.finished_at,
                        "parent_id": t.parent_id,
                        "root_id": t.root_id,
                        "can_delete": deletion_block(t, busy_roots) is None,
                        "delete_block_reason": deletion_block(t, busy_roots),
                    }
                    for t, email, title in rows
                ],
            }

    async def remove_tasks(identifiers: list[str]) -> DeletedTasks:
        identifiers = sorted(set(identifiers))
        async with db.sessions.begin() as session:
            # Lock roots in stable order. Admission cannot add children once a root
            # is terminal; history and official workflow stores remain untouched.
            roots = list(
                await session.scalars(
                    select(Task)
                    .where(Task.id.in_(identifiers))
                    .order_by(Task.id)
                    .with_for_update()
                )
            )
            if len(roots) != len(identifiers):
                raise HTTPException(404, "部分任务已不存在，请刷新后重试。")
            for task in roots:
                reason = deletion_block(task, set())
                if reason:
                    raise HTTPException(409, reason)
                if task.root_id != task.id:
                    raise HTTPException(409, "任务关联不一致，无法删除。")
            tree = list(
                await session.scalars(select(Task).where(Task.root_id.in_(identifiers)))
            )
            if any(t.status not in FINISHED or t.id in manager.live for t in tree):
                raise HTTPException(409, deletion_block(roots[0], set(identifiers)))
            owners = {t.id: t.owner_id for t in roots}
            if any(t.owner_id != owners[t.root_id] for t in tree):
                raise HTTPException(409, "任务归属不一致，无法删除。")
            timestamp = datetime.now(UTC).isoformat()
            removed = 0
            for task in tree:
                if task.admin_deleted_at is None:
                    task.admin_deleted_at = timestamp
                    removed += 1
        return DeletedTasks(deleted_tasks=removed)

    @api.post("/tasks/delete")
    async def delete_tasks(body: DeleteTasks) -> DeletedTasks:
        return await remove_tasks(body.task_ids)

    @api.delete("/tasks/{task_id}")
    async def delete_task(task_id: str) -> DeletedTasks:
        return await remove_tasks([task_id])

    @api.get("/agents")
    async def agents(
        offset: Annotated[int, Query(ge=0)] = 0,
        search: str = "",
        status: Literal["", "draft", "published", "archived"] = "",
        owner_id: uuid.UUID | None = None,
    ) -> dict:
        statement = (
            select(AgentDefinition, User.email, AgentVersion.definition)
            .outerjoin(User, AgentDefinition.owner_id == User.id)
            .outerjoin(
                AgentVersion, AgentDefinition.published_version == AgentVersion.id
            )
        )
        if owner_id:
            statement = statement.where(AgentDefinition.owner_id == owner_id)
        if search.strip():
            pattern = search_pattern(search)
            statement = statement.where(
                AgentDefinition.name.ilike(pattern, escape="\\")
                | User.email.ilike(pattern, escape="\\")
            )
        if status == "archived":
            statement = statement.where(AgentDefinition.archived.is_(True))
        else:
            statement = statement.where(AgentDefinition.archived.is_(False))
            if status:
                statement = statement.where(
                    AgentDefinition.published_version.is_(None)
                    if status == "draft"
                    else AgentDefinition.published_version.is_not(None)
                )
        async with db.sessions() as session:
            total = await session.scalar(
                select(func.count()).select_from(statement.subquery())
            )
            rows = (
                await session.execute(
                    statement.order_by(
                        AgentDefinition.created_at.desc(), AgentDefinition.id
                    )
                    .offset(offset)
                    .limit(50)
                )
            ).all()
            skill_ids = {
                b["id"]
                for a, _, published in rows
                for definition in (a.draft, published or {})
                for b in definition.get("skills", [])
            }
            names = dict(
                (
                    await session.execute(
                        select(Skill.id, Skill.name).where(Skill.id.in_(skill_ids))
                    )
                ).all()
            )
            return {
                "total": total,
                "items": [
                    {
                        "id": a.id,
                        "name": a.name,
                        "description": a.description,
                        "published_version": a.published_version,
                        "owner": email or "已删除账户",
                        "status": "已删除"
                        if a.archived
                        else "已发布"
                        if a.published_version
                        else "草稿",
                        "created_at": a.created_at,
                        "can_delete": not a.archived,
                        "draft_skills": [
                            names.get(b["id"], "已移除的技能")
                            for b in a.draft.get("skills", [])
                        ],
                        "published_skills": [
                            names.get(b["id"], "已移除的技能")
                            for b in (published or {}).get("skills", [])
                        ],
                    }
                    for a, email, published in rows
                ],
            }

    @api.post("/agents/delete")
    async def delete_agents(body: DeleteAgents) -> DeletedAgents:
        identifiers = sorted(set(body.agent_ids))
        async with db.sessions.begin() as session:
            agents = list(
                await session.scalars(
                    select(AgentDefinition)
                    .where(AgentDefinition.id.in_(identifiers))
                    .order_by(AgentDefinition.id)
                    .with_for_update()
                )
            )
            if len(agents) != len(identifiers):
                raise HTTPException(404, "部分智能体不存在，请刷新列表后重试。")
            deleted = sum(not agent.archived for agent in agents)
            for agent in agents:
                # Same archival semantics as the catalog's single-agent deletion:
                # immutable versions, admitted tasks and history remain available.
                agent.archived = True
        return DeletedAgents(deleted_agents=deleted)

    return api
