"""Owner-wide current actions, live background jobs and recent outcomes."""

from collections import defaultdict
from datetime import datetime
from typing import cast
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, case, or_, select
from sqlalchemy.orm import aliased, raiseload

from ..storage import Conversation, Database, Task, TaskInput, now_utc
from .chat import TaskStatus
from .interactions import TaskActions
from .views import human_actions, open_actions


class ActivityItem(BaseModel):
    conversation_id: str
    title: str
    work_title: str | None = None
    unread_report_id: str | None = None
    task_id: str
    name: str
    prompt: str
    background: bool
    status: TaskStatus
    created_at: datetime
    finished_at: datetime | None
    result: str | None
    pending_actions: list[TaskActions]


async def activity(db: Database, owner: UUID) -> list[ActivityItem]:
    async with db.sessions() as session:
        if session.get_bind().dialect.name == "postgresql":
            await session.connection(
                execution_options={"isolation_level": "REPEATABLE READ"}
            )
        # Keep every pending action, including a question from a nested worker.
        # Only the completed list is bounded. Avoid fetching version definitions
        # and private connection snapshots on each refresh.
        name = TaskInput.execution_spec["agent_name"].as_string()
        pending = list(
            await session.execute(
                select(Task, name)
                .options(raiseload(Task.inputs), raiseload(Task.version))
                .join(TaskInput, TaskInput.task_id == Task.id)
                .where(
                    Task.owner_id == owner,
                    Task.pause_id.is_not(None),
                    Task.stop_requested_at.is_(None),
                    Task.outcome.is_(None),
                )
                .order_by(Task.created_at, Task.id)
            )
        )
        actions = await open_actions(session, [task for task, _ in pending])
        groups: dict[tuple[str, str], list[TaskActions]] = defaultdict(list)
        for task, actor in pending:
            if cards := human_actions(actions[task.id]):
                groups[task.conversation_id, task.root_id].append(
                    TaskActions(
                        task_id=task.id,
                        parent_id=task.parent_id,
                        name=actor,
                        actions=cards,
                    )
                )

        report = aliased(Task)
        unread = case(
            (
                and_(report.outcome.is_not(None), report.report_read_at.is_(None)),
                report.id,
            )
        )
        roots = (
            select(
                Task,
                Conversation.title,
                name,
                TaskInput.request_body["prompt"].as_string(),
                TaskInput.request_body["background_title"].as_string(),
                unread,
            )
            .options(raiseload(Task.inputs), raiseload(Task.version))
            .outerjoin(
                report,
                and_(
                    Task.reported_by == report.id,
                    report.is_report.is_(True),
                    report.owner_id == owner,
                    report.conversation_id == Task.conversation_id,
                ),
            )
            .join(Conversation, Conversation.id == Task.conversation_id)
            .join(TaskInput, TaskInput.task_id == Task.id)
            .where(
                Task.owner_id == owner,
                Task.parent_id.is_(None),
                Conversation.user_id == owner,
                Conversation.archived.is_(False),
                Conversation.workflow_draft_id.is_(None),
                Conversation.legacy.is_(False),
            )
        )
        active = roots.where(
            Task.outcome.is_(None),
            or_(
                Task.background_for.is_not(None),
                Task.id.in_([tid for _, tid in groups]),
            ),
        ).order_by(Task.created_at.desc(), Task.id)
        recent = (
            roots.where(Task.outcome.is_not(None), Task.background_for.is_not(None))
            .order_by(Task.finished_at.desc(), Task.id)
            .limit(20)
        )
        unseen = roots.where(unread.is_not(None)).order_by(
            Task.finished_at.desc(), Task.id
        )
        items = []
        seen = set()
        for query in (active, unseen, recent):
            for (
                root,
                title,
                agent,
                prompt,
                work_title,
                unread_id,
            ) in await session.execute(query):
                if root.id in seen:
                    continue
                seen.add(root.id)
                cards = groups.get((root.conversation_id, root.id), [])
                if root.foreground and not cards:
                    continue
                summary = (root.resolution or {}).get("summary")
                items.append(
                    ActivityItem(
                        conversation_id=root.conversation_id,
                        title=title,
                        work_title=work_title,
                        unread_report_id=unread_id,
                        task_id=root.id,
                        name=agent,
                        prompt=prompt[:240],
                        background=bool(root.background_for),
                        created_at=root.created_at,
                        finished_at=root.finished_at,
                        status=cast(TaskStatus, root.status),
                        result=summary[:400] if summary else None,
                        pending_actions=cards,
                    )
                )
        return sorted(items, key=lambda item: not item.pending_actions)


async def read_report(db: Database, owner: UUID, tid: str) -> None:
    """Mark just the visible report, including all jobs combined in it."""
    async with db.sessions.begin() as session:
        report = await session.scalar(
            select(Task)
            .options(raiseload(Task.inputs), raiseload(Task.version))
            .join(Conversation, Conversation.id == Task.conversation_id)
            .where(
                Task.owner_id == owner,
                Conversation.user_id == owner,
                Task.id == tid,
                Task.is_report.is_(True),
                Task.outcome.is_not(None),
            )
            .with_for_update(of=Task)
        )
        if not report:
            raise HTTPException(404, "未找到回报。")
        if report.report_read_at is None:
            report.report_read_at = now_utc()
