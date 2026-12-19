"""Shared administrator task selection and native Session grouping."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import String, and_, case, cast, func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from .storage import Conversation, Task, TaskInput, User, utc


@dataclass(frozen=True)
class TaskFilters:
    status: str = ""
    search: str = ""
    period: Literal["", "1", "7", "30"] = ""
    kind: Literal["", "root", "child"] = ""
    worker: Literal["", "attached"] = ""
    agent_id: str = ""
    owner_id: uuid.UUID | None = None


def task_filters(
    status: str = "",
    search: str = "",
    period: Literal["", "1", "7", "30"] = "",
    kind: Literal["", "root", "child"] = "",
    worker: Literal["", "attached"] = "",
    agent_id: str = "",
    owner_id: uuid.UUID | None = None,
) -> TaskFilters:
    return TaskFilters(status, search, period, kind, worker, agent_id, owner_id)


class TaskSessionRead(BaseModel):
    key: str
    anchor_task_id: str
    session_id: str
    legacy: bool
    owner_id: uuid.UUID
    owner: str
    conversation_id: str
    title: str
    kind: Literal["root", "child"]
    parent_id: str | None
    task_count: int
    statuses: dict[str, int]
    first_at: str
    last_at: str


class TaskSessionPage(BaseModel):
    total: int
    task_total: int
    items: list[TaskSessionRead]


def search_pattern(value: str) -> str:
    return (
        "%"
        + value.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        + "%"
    )


def is_archive():
    return func.coalesce(TaskInput.execution_spec["legacy"].as_boolean(), False)


def effective_session_id():
    # Root turns share a logical conversation, each child owns its own history.
    return case(
        (is_archive(), TaskInput.session_key),
        (Task.parent_id.is_(None), Task.conversation_id),
        else_=TaskInput.session_key,
    )


def session_key():
    # Length prefixes make Conversation/Session boundaries unambiguous even for
    # legacy identifiers containing separators. The storage kind stays explicit.
    identifier = effective_session_id()
    return (
        case((is_archive(), literal("legacy")), else_=literal("native"))
        + literal("|")
        + cast(Task.owner_id, String)
        + literal("|")
        + cast(func.length(Task.conversation_id), String)
        + literal(":")
        + Task.conversation_id
        + literal("|")
        + cast(func.length(identifier), String)
        + literal(":")
        + identifier
    )


def task_query(filters: TaskFilters, attached: list[str]) -> Select:
    statement = (
        select(
            Task,
            User.email.label("owner_email"),
            Conversation.title.label("conversation_title"),
            session_key().label("session_key"),
            effective_session_id().label("effective_session_id"),
            is_archive().label("legacy_session"),
        )
        .join(TaskInput, TaskInput.task_id == Task.id)
        .outerjoin(User, Task.owner_id == User.id)
        .outerjoin(
            Conversation,
            and_(
                Task.conversation_id == Conversation.id,
                Task.owner_id == Conversation.user_id,
            ),
        )
        .where(Task.admin_hidden_at.is_(None))
    )
    if filters.owner_id:
        statement = statement.where(Task.owner_id == filters.owner_id)
    if filters.status:
        statement = statement.where(Task.status == filters.status)
    if filters.search.strip():
        pattern = search_pattern(filters.search)
        statement = statement.where(
            User.email.ilike(pattern, escape="\\")
            | Task.id.ilike(pattern, escape="\\")
            | Conversation.title.ilike(pattern, escape="\\")
            | TaskInput.request_body["prompt"].as_string().ilike(pattern, escape="\\")
            | TaskInput.execution_spec["agent_name"]
            .as_string()
            .ilike(pattern, escape="\\")
        )
    if filters.worker:
        statement = statement.where(Task.id.in_(attached))
    if filters.agent_id:
        statement = statement.where(
            TaskInput.execution_spec["agent_id"]
            .as_string()
            .in_([filters.agent_id, "draft:" + filters.agent_id])
        )
    if filters.period:
        since = datetime.now(UTC) - timedelta(days=int(filters.period))
        statement = statement.where(Task.created_at >= since)
    if filters.kind:
        statement = statement.where(
            Task.parent_id.is_(None)
            if filters.kind == "root"
            else Task.parent_id.is_not(None)
        )
    return statement


def scoped_task_query(
    statement: Select,
    *,
    session_id: str,
    legacy_session: bool | None,
    conversation_id: str,
) -> Select:
    if session_id:
        statement = statement.where(effective_session_id() == session_id)
    if legacy_session is not None:
        statement = statement.where(is_archive() if legacy_session else ~is_archive())
    if conversation_id:
        statement = statement.where(Task.conversation_id == conversation_id)
    return statement


def chronological_tasks(statement: Select) -> Select:
    return statement.order_by(Task.created_at.asc(), Task.id)


def with_session_order(
    statement: Select,
    *,
    session_id: str,
    legacy_session: bool | None,
    conversation_id: str,
    owner_id: uuid.UUID | None,
) -> Select:
    if not session_id:
        return statement.add_columns(literal(None).label("session_order"))
    # Only identity constraints narrow the ranking. Hidden Tasks retain their
    # original position, and ordinary filters cannot renumber later work.
    ranked = scoped_task_query(
        select(
            Task.id.label("ranked_task_id"),
            func.row_number()
            .over(
                partition_by=session_key(),
                order_by=(
                    Task.created_at.asc(),
                    Task.id.asc(),
                ),
            )
            .label("session_order"),
        ).join(TaskInput, TaskInput.task_id == Task.id),
        session_id=session_id,
        legacy_session=legacy_session,
        conversation_id=conversation_id,
    )
    if owner_id:
        ranked = ranked.where(Task.owner_id == owner_id)
    positions = ranked.subquery()
    return statement.join(positions, Task.id == positions.c.ranked_task_id).add_columns(
        positions.c.session_order
    )


async def task_session_page(
    session: AsyncSession, statement: Select, offset: int
) -> TaskSessionPage:
    matched = statement.add_columns(Task.status.label("status")).subquery()
    c = matched.c
    grouped = (
        select(
            c.session_key,
            c.effective_session_id,
            c.legacy_session,
            c.owner_id,
            c.conversation_id,
            func.max(c.owner_email).label("owner_email"),
            func.max(c.conversation_title).label("conversation_title"),
            func.count().label("task_count"),
            func.min(c.created_at).label("first_at"),
            func.max(
                case(
                    (c.finished_at > c.created_at, c.finished_at),
                    else_=c.created_at,
                )
            ).label("last_at"),
        )
        .group_by(
            c.session_key,
            c.effective_session_id,
            c.legacy_session,
            c.owner_id,
            c.conversation_id,
        )
        .subquery()
    )
    total = await session.scalar(select(func.count()).select_from(grouped))
    task_total = await session.scalar(select(func.count()).select_from(matched))
    representative = select(
        c.session_key,
        c.id.label("anchor_task_id"),
        c.parent_id,
        func.row_number()
        .over(
            partition_by=c.session_key,
            order_by=(
                c.created_at.asc(),
                c.id.asc(),
            ),
        )
        .label("position"),
    ).subquery()
    rows = (
        (
            await session.execute(
                select(
                    grouped, representative.c.parent_id, representative.c.anchor_task_id
                )
                .join(
                    representative,
                    and_(
                        grouped.c.session_key == representative.c.session_key,
                        representative.c.position == 1,
                    ),
                )
                .order_by(grouped.c.last_at.desc(), grouped.c.session_key)
                .offset(offset)
                .limit(50)
            )
        )
        .mappings()
        .all()
    )
    statuses: dict[str, dict[str, int]] = {}
    keys = [row["session_key"] for row in rows]
    if keys:
        counts = await session.execute(
            select(c.session_key, c.status, func.count())
            .where(c.session_key.in_(keys))
            .group_by(c.session_key, c.status)
        )
        for key, status, count in counts:
            statuses.setdefault(key, {})[status] = count
    return TaskSessionPage(
        total=total or 0,
        task_total=task_total or 0,
        items=[
            TaskSessionRead(
                key=row["session_key"],
                anchor_task_id=row["anchor_task_id"],
                session_id=row["effective_session_id"],
                legacy=row["legacy_session"],
                owner_id=row["owner_id"],
                owner=row["owner_email"] or "已删除账户",
                conversation_id=row["conversation_id"],
                title=row["conversation_title"] or "来源会话已移除",
                kind="child" if row["parent_id"] else "root",
                parent_id=row["parent_id"],
                task_count=row["task_count"],
                statuses=statuses.get(row["session_key"], {}),
                first_at=utc(row["first_at"]).isoformat(),
                last_at=utc(row["last_at"]).isoformat(),
            )
            for row in rows
        ],
    )
