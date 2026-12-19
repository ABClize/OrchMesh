"""Ownership, writing rights and the creation tree for internal collaborations."""

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Artifact, Delegation, Task, TaskInput, User, now_utc
from .admission import (
    Submission,
    check_identity,
    create_task,
    file_grants,
    owned_conversation,
)
from .operations import unconfirmed_tasks
from .views import file_summary


class NoLongerActive(Exception):
    """This decision has lost its write authority. It must not publish a failure."""


@dataclass(frozen=True)
class Claim:
    task_id: str
    root_id: str
    owner: uuid.UUID
    conversation_id: str
    epoch: int

    @property
    def turn_id(self) -> str:
        return f"{self.task_id}/{self.epoch}"

    def verify(self, task: Task) -> None:
        if (
            task.id != self.task_id
            or task.owner_id != self.owner
            or task.root_id != self.root_id
            or task.conversation_id != self.conversation_id
            or task.writer_epoch != self.epoch
            or task.status != "running"
        ):
            raise NoLongerActive

    @classmethod
    def current(cls, task: Task) -> "Claim":
        return cls(
            task.id,
            task.root_id,
            task.owner_id,
            task.conversation_id,
            task.writer_epoch,
        )


async def locked_task(
    session: AsyncSession, tid: str, owner: uuid.UUID | None = None
) -> Task:
    """All tree mutations lock the root first. Read again after waiting for it."""
    scope = await session.execute(
        select(Task.root_id, Task.owner_id, Task.conversation_id).where(Task.id == tid)
    )
    info = scope.one_or_none()
    if info is None or (owner is not None and owner != info.owner_id):
        raise HTTPException(404, "Task not found")
    base = (
        select(Task)
        .where(
            Task.owner_id == info.owner_id,
            Task.root_id == info.root_id,
            Task.conversation_id == info.conversation_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    root = await session.scalar(base.where(Task.id == info.root_id))
    if root is None or root.parent_id is not None:
        raise HTTPException(409, "任务归属不完整")
    if tid == root.id:
        return root
    task = await session.scalar(base.where(Task.id == tid))
    if task is None or task.parent_id is None:
        raise HTTPException(409, "任务归属不完整")
    return task


async def authorized(
    session: AsyncSession, token: Claim, *, collaboration: bool = False
) -> Task:
    task = await locked_task(session, token.task_id, token.owner)
    token.verify(task)
    user = await session.get(User, task.owner_id)
    if not user or not user.is_active:
        raise HTTPException(403, "Account unavailable")
    if collaboration and "collaboration" not in task.definition.get("tools", []):
        raise HTTPException(403, "此任务没有协作权限")
    return task


def same_tree(task: Task):
    return select(Task).where(
        Task.owner_id == task.owner_id,
        Task.root_id == task.root_id,
        Task.conversation_id == task.conversation_id,
    )


async def claim(session: AsyncSession, tid: str) -> Claim:
    task = await locked_task(session, tid)
    if task.status != "accepted":
        raise NoLongerActive
    task.started_at = now_utc()
    task.writer_epoch += 1
    return Claim.current(task)


def status(task: Task) -> dict:
    return {
        "id": task.id,
        "task_id": task.id,
        "parent_id": task.parent_id,
        "agent_id": task.agent_id,
        "version_id": task.version_id,
        "name": task.inputs.execution_spec["agent_name"],
        "status": task.status,
        "work_key": task.request_key if task.parent_id else None,
    }


async def delegate(
    service,
    token: Claim,
    call_id: str,
    agent_id: str,
    task: str,
    work_key: str,
    *,
    input_ids: list[str] | None = None,
    version_id: str | None = None,
    retry_of: str | None = None,
) -> dict:
    """The first creator owns cancellation. Other callers get a reference only."""
    if not (1 <= len(work_key.strip()) <= 70) or not task.strip() or len(task) > 32000:
        raise HTTPException(422, "任务内容或工作键无效")
    if not agent_id or agent_id.startswith("draft:"):
        raise HTTPException(422, "只能委派给已发布的智能体")
    request = Submission(
        agent_id=agent_id,
        prompt=task,
        input_ids=sorted(set(input_ids or [])),
        version_id=version_id,
    )
    async with service.db.sessions.begin() as session:
        conv = await owned_conversation(session, token.owner, token.conversation_id)
        parent = await authorized(session, token, collaboration=True)
        root = await session.get(Task, token.root_id)
        if not root or root.outcome or root.stop_requested_at:
            raise NoLongerActive
        prior = await session.get(Delegation, (parent.id, token.turn_id, call_id))
        target = await session.scalar(
            same_tree(parent).where(
                Task.parent_id.is_not(None), Task.request_key == work_key
            )
        )
        reused = target is not None
        if prior and (not target or prior.target_id != target.id):
            raise HTTPException(409, "原调用已用于另一项工作")
        if target:
            if target.id == parent.id or target.inputs.retry_of != retry_of:
                raise HTTPException(409, "不能将当前任务或不同重做请求作为委派目标")
            check_identity(target, conv.id, request)
            if not prior:
                # A guessed work key cannot substitute for the caller's own grants.
                await file_grants(session, conv, parent, request.input_ids)
        else:
            # locked_task already holds the root lock. Parallel delegates
            # cannot both admit the last slot. References consume no slots.
            total = await session.scalar(
                same_tree(parent).with_only_columns(func.count(Task.id))
            )
            if (
                total is None
                or total >= root.inputs.execution_spec["max_tasks_per_root"]
            ):
                raise HTTPException(
                    409, "已达到本次协作的任务数上限。请复用已有任务或直接完成。"
                )
            if retry_of:
                original = await session.scalar(
                    same_tree(parent).where(
                        Task.id == retry_of, Task.parent_id == parent.id
                    )
                )
                if not original or original.outcome not in (
                    "failed",
                    "expired",
                    "cancelled",
                ):
                    raise HTTPException(409, "只能重做自己委派且未成功的已结束工作")
            unresolved = await session.execute(
                select(TaskInput.task_id, TaskInput.request_body).where(
                    TaskInput.task_id.in_(unconfirmed_tasks(parent))
                )
            )
            for tid, previous in unresolved:
                if tid == retry_of or (
                    previous.get("agent_id") == request.agent_id
                    and previous["prompt"].strip() == request.prompt.strip()
                    and previous.get("input_ids", []) == request.input_ids
                ):
                    raise HTTPException(409, "上次委派有操作未能核实，不能自动重做。")
            target = await create_task(
                session,
                service.settings,
                service,
                conv,
                request,
                work_key,
                parent=parent,
                retry_of=retry_of,
            )
        if not prior:
            prior = Delegation(
                caller_id=parent.id,
                turn_id=token.turn_id,
                call_id=call_id,
                target_id=target.id,
                reused=reused,
            )
            session.add(prior)
        return {
            "task_id": target.id,
            "version_id": target.version_id,
            "reused": prior.reused,
        }


async def task_statuses(service, token: Claim) -> list[dict]:
    async with service.db.sessions.begin() as session:
        actor = await authorized(session, token, collaboration=True)
        rows = await session.scalars(
            same_tree(actor).order_by(Task.created_at, Task.id)
        )
        return [status(t) for t in rows]


async def task_result(service, token: Claim, task_id: str) -> dict:
    async with service.db.sessions.begin() as session:
        actor = await authorized(session, token, collaboration=True)
        task = await session.scalar(same_tree(actor).where(Task.id == task_id))
        assignment = await session.scalar(
            select(Delegation)
            .where(Delegation.caller_id == actor.id, Delegation.target_id == task_id)
            .order_by(
                Delegation.collected_at.is_(None),
                Delegation.turn_id,
                Delegation.call_id,
            )
            .limit(1)
        )
        if not task or not assignment:
            raise HTTPException(404, "Task not found")
        data = status(task)
        if task.outcome:
            data["result"] = (task.resolution or {}).get("summary")
            data["error"] = task.error
            data["artifacts"] = []
        if task.outcome == "succeeded":
            if not assignment.collected_at:
                assignment.collected_at = now_utc()
            files = await session.scalars(
                select(Artifact)
                .where(
                    Artifact.task_id == task.id,
                    Artifact.owner_id == actor.owner_id,
                    Artifact.conversation_id == actor.conversation_id,
                )
                .order_by(Artifact.id)
            )
            for row in files:
                info = file_summary(row)
                if "execution" in actor.definition.get("tools", []):
                    info["input_path"] = f"/inputs/{row.id}/{row.name}"
                data["artifacts"].append(info)
        return data
