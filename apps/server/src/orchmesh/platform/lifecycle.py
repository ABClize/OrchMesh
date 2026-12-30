"""Only this module may publish a task outcome. Run within the caller's transaction."""

import uuid
from dataclasses import asdict, dataclass
from typing import Literal

from fastapi import HTTPException
from pydantic_ai import Conversation, ModelRetry
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import PendingAction, SandboxBinding, Task, utc
from . import history
from .artifacts import publish
from .coordination import (
    Claim,
    NoLongerActive,
    ResultUnavailable,
    authorized,
    claim,
    collect_result,
    locked_task,
    require_resources,
    same_tree,
)
from .delivery import Selection, check_success, publish_selection
from .dispatch import Dispatch, close_workflow_id
from .interactions import ApprovalDecision
from .operations import outstanding, unconfirmed_tasks
from .pauses import Action, clock, deferred_actions, notify_waiters, pause, resolve

Outcome = Literal["succeeded", "failed", "expired", "cancelled"]
type StopBranches = dict[str, StopBranches]


@dataclass(frozen=True)
class Resume:
    token: Claim
    results: dict


@dataclass(frozen=True)
class Wait:
    timeout: float | None


@dataclass(frozen=True)
class Join:
    pause_id: str


async def actions(session, task):
    return list(
        await session.scalars(
            select(PendingAction)
            .where(
                PendingAction.task_id == task.id,
                PendingAction.pause_id == task.pause_id,
            )
            .order_by(PendingAction.call_id)
        )
    )


async def active_children(session, task):
    return list(
        await session.scalars(
            same_tree(task)
            .where(Task.parent_id == task.id, Task.outcome.is_(None))
            .order_by(Task.id)
        )
    )


async def stop_tree(session: AsyncSession, dispatch: Dispatch, task: Task) -> None:
    if task.outcome or task.stop_requested_at:
        return
    tree = list(
        await session.scalars(
            same_tree(task)
            .where(Task.outcome.is_(None))
            .order_by(Task.id)
            .with_for_update()
        )
    )
    by_parent: dict[str, list[Task]] = {}
    for child in tree:
        if child.parent_id:
            by_parent.setdefault(child.parent_id, []).append(child)
    at = await clock(session)
    tids: list[str] = []

    def revoke(target: Task) -> StopBranches:
        tids.append(target.id)
        if not target.stop_requested_at:
            target.stop_requested_at = at
            target.writer_epoch += 1
        return {c.id: revoke(c) for c in by_parent.get(target.id, [])}

    # Freeze only creation edges. Reuse and waiting do not transfer ownership.
    children = revoke(task)
    await dispatch.enqueue(
        session,
        "close_tasks",
        close_workflow_id(task.id),
        task.id,
        children,
        tids,
    )


async def stop(service, owner: uuid.UUID, cid: str, tid: str) -> str:
    async with service.db.sessions.begin() as session:
        task = await locked_task(session, tid, owner)
        if task.conversation_id != cid:
            raise HTTPException(404, "Task not found")
        if not task.outcome and not task.stop_requested_at:
            task.stopped_by_owner = True
        await stop_tree(session, service, task)
        return task.status


async def _settle(
    session: AsyncSession,
    dispatch: Dispatch,
    task: Task,
    outcome: Outcome,
    result: dict,
) -> None:
    if task.outcome or (outcome == "cancelled") != (task.stop_requested_at is not None):
        raise NoLongerActive
    if await active_children(session, task):
        raise ValueError("Active children cannot be orphaned")
    if await session.scalar(
        select(SandboxBinding.task_id).where(
            SandboxBinding.task_id == task.id, SandboxBinding.released_at.is_(None)
        )
    ):
        raise ValueError("The sandbox has not been released")
    if (
        task.workflow_version_id
        and outcome != "succeeded"
        and await session.scalar(unconfirmed_tasks(task))
    ):
        result = {
            **result,
            "error": result.get("error", "")
            + "有外部操作结果未知，请在任务详情中核实，勿重复执行。",
        }
    if outcome == "succeeded":
        await require_resources(session, task)
        check_success(task, result)
    at = await clock(session)
    if task.pause_id:
        for row in await actions(session, task):
            if not row.resolved_at:
                resolve(row, at, closed=outcome)
    task.pause_id = None
    task.finished_at = at
    task.outcome = outcome
    if outcome != "succeeded" and task.workflow_steps:
        # Waiting nodes can no longer consume a child result after settlement.
        task.workflow_steps = {
            key: {**step, "status": "cancelled", "finished_at": at.isoformat()}
            if step["status"] in ("pending", "waiting")
            else step
            for key, step in task.workflow_steps.items()
        }
    source = result.get("selection")
    task.resolution = {
        "head": task.inputs.start_after_entry,
        "source_session": task.inputs.execution_spec.get("source_session"),
        "checkpoint": task.inputs.execution_spec.get("checkpoint"),
        **{k: v for k, v in result.items() if k != "selection"},
    }
    if outcome == "succeeded":
        directory = dispatch.settings.data_dir.resolve()
        if not source:
            await publish(session, directory, task)
        else:
            selection = Selection(**source)
            if selection.kind == "present":
                await publish(session, directory, task, only=selection.key)
                await session.flush()
            delivered = await publish_selection(session, directory, task, selection)
            task.resolution = {
                **(task.resolution or {}),
                "delivery": delivered,
                "summary": f"已交付原件 {delivered['name']}。",
            }
    await notify_waiters(session, dispatch, task, at)


async def confirm_stop(session: AsyncSession, dispatch: Dispatch, tid: str) -> None:
    """The control workflow has revoked the worker and verified guest exit."""
    task = await locked_task(session, tid)
    if task.outcome == "cancelled":
        return
    await _settle(session, dispatch, task, "cancelled", {})


async def finish(
    session: AsyncSession,
    dispatch: Dispatch,
    token: Claim,
    outcome: Outcome,
    result: dict,
) -> str | None:
    task = await locked_task(session, token.task_id)
    token.verify(task)
    if outcome == "cancelled":
        raise ValueError("Only the stop workflow can confirm cancellation")
    children = await active_children(session, task)
    if not children:
        await _settle(session, dispatch, task, outcome, result)
        return None
    if outcome != "succeeded":
        for child in children:
            await stop_tree(session, dispatch, child)
    return await pause(
        session,
        token,
        [
            Action(
                "finish",
                "join",
                {
                    "mode": "all",
                    "task_ids": [c.id for c in children],
                    "outcome": outcome,
                    "result": result,
                },
            )
        ],
    )


async def publish_turn(
    session: AsyncSession,
    dispatch: Dispatch,
    token: Claim,
    conversation: Conversation,
    summary: str | Selection | None,
    workspace: dict,
) -> str | Claim | None:
    """Commit the history and its pending batch or delivery in one transaction."""
    task = await locked_task(session, token.task_id)
    token.verify(task)
    pending = conversation.deferred_tool_requests
    if (pending is None) == (summary is None):
        raise ValueError("Expected either a final answer or a deferred batch")
    if pending is not None:
        await require_resources(session, task)
    if task.is_report and (fixed := task.inputs.request_body.get("workflow_report")):
        suffix = ("\n\n" if summary else "") + fixed
        conversation = history.append_workflow_report(conversation, suffix)
        summary = (summary if isinstance(summary, str) else "") + suffix
    cursor = await history.save(session, task, conversation)
    if pending is not None:
        return await pause(
            session,
            token,
            deferred_actions(pending),
            question_timeout=dispatch.settings.question_timeout,
            approval_timeout=dispatch.settings.approval_timeout,
        )
    if task.supplements and not task.supplements[-1]["included"]:
        # A correction arrived during the last model request. The same root
        # must see it before publishing, using its remaining request budget.
        task.writer_epoch += 1
        return Claim.current(task)
    final = (
        {"selection": asdict(summary)}
        if isinstance(summary, Selection)
        else {"summary": summary}
    )
    return await finish(
        session,
        dispatch,
        token,
        "succeeded",
        {**final, **workspace, **cursor},
    )


async def fail_boundary(
    session: AsyncSession,
    dispatch: Dispatch,
    tid: str,
    message: str,
    token: Claim | None = None,
    pid: str | None = None,
) -> str | None:
    """The preceding unit rolled back. Claim only that exact start, turn or pause."""

    if token is None and pid is None:
        token = await claim(session, tid)
    if pid is not None:
        task = await locked_task(session, tid)
        if task.status != "waiting" or task.pause_id != pid:
            raise NoLongerActive
        at = await clock(session)
        for row in await actions(session, task):
            if not row.resolved_at:
                resolve(row, at, closed="failed")
        task.pause_id = None
        task.writer_epoch += 1
        token = Claim.current(task)
    if token is None or token.task_id != tid:
        raise NoLongerActive
    task = await locked_task(session, tid)
    token.verify(task)
    if task.is_report and (
        task.inputs.request_body.get("review_workflows")
        or task.inputs.request_body.get("workflow_report")
    ):
        from .background import raw_report, report_sources

        jobs = await report_sources(session, task)
        conversation = await history.load(session, task, resuming=False)
        conversation.new_message_index = len(conversation.messages)
        text = "助手未能整理本次回报，以下是各任务的原始结果。\n\n" + "\n\n".join(
            raw_report(job) for job in jobs
        )
        conversation = history.append_workflow_report(conversation, text)
        cursor = await history.save(session, task, conversation)
        return await finish(
            session, dispatch, token, "succeeded", {"summary": text, **cursor}
        )
    if await outstanding(session, tid):
        message += " 有操作未收到回执，无法确认是否已经执行。请先核实，避免重复操作。"
    return await finish(session, dispatch, token, "failed", {"error": message})


async def advance(
    session: AsyncSession, dispatch: Dispatch, tid: str, pid: str
) -> Resume | Wait | Join | None:
    task = await locked_task(session, tid)
    if task.status != "waiting" or task.pause_id != pid:
        raise NoLongerActive
    rows = await actions(session, task)
    if not rows:
        raise ValueError("Incomplete pause")
    at = await clock(session)
    # An unanswered approval expires as a denial. An unanswered question
    # still expires the task. Reviews have no automatic acknowledgement.
    for row in rows:
        if (
            row.kind == "approval"
            and not row.resolved_at
            and row.deadline
            and utc(row.deadline) <= at
        ):
            resolve(row, at, closed="expired")
            task.revision += 1
    unresolved = [r for r in rows if not r.resolved_at]
    deadlines = [utc(r.deadline) for r in unresolved if r.deadline]
    expired = bool(deadlines and min(deadlines) <= at)
    if unresolved and not expired:
        return Wait(
            timeout=(min(deadlines) - at).total_seconds() if deadlines else None
        )
    task.pause_id = None
    task.writer_epoch += 1
    token = Claim.current(task)
    if expired:
        for row in unresolved:
            resolve(row, at, closed="expired")
        await session.flush()
        join = await finish(
            session, dispatch, token, "expired", {"error": "提问已超时。"}
        )
        return Join(join) if join else None
    if rows[0].kind == "join":
        candidate = rows[0].payload
        await _settle(
            session, dispatch, task, candidate["outcome"], candidate["result"]
        )
        return None
    results = {}
    for row in rows:
        if row.kind != "approval":
            results[row.call_id] = row.resolution["result"]
            continue
        answer = row.resolution.get("answer", {})
        approved = answer.get("approved") is True
        notice = ""
        if row.resolution.get("closed") == "duplicate":
            notice = "同批重复请求，未再执行。"
        elif row.resolution.get("closed") == "expired" or (
            approved and (not row.deadline or utc(row.deadline) <= at)
        ):
            row.resolution = {**row.resolution, "closed": "expired"}
            approved, notice = False, "本次批准已过期，未执行。"
        elif not approved:
            notice = "用户已在审批卡上拒绝此次操作。本次未执行。"
        if approved:
            row.resolution = {**row.resolution, "granted_epoch": token.epoch}
        results[row.call_id] = ApprovalDecision(
            pid,
            row.payload["operation_id"],
            approved,
            answer.get("reason") or "",
            public_denial=notice,
        )
    collections = [
        row
        for row in rows
        if row.kind == "wait"
        and "collect" in row.payload
        and "tasks" in results[row.call_id]
    ]
    if collections:
        # Only the resumed caller can collect. A wakeup grants no file access.
        await session.flush()
        actor = await authorized(session, token, collaboration=True)
        for row in collections:
            (target_id,) = row.depends_on
            try:
                results[row.call_id] = await collect_result(
                    session, dispatch, actor, target_id, **row.payload["collect"]
                )
            except ModelRetry as exc:
                # Pydantic AI handles a deferred retry on the original call ID.
                results[row.call_id] = ModelRetry(exc.message)
            except ResultUnavailable as exc:
                results[row.call_id] = exc.as_result()
    return Resume(token=token, results=results)
