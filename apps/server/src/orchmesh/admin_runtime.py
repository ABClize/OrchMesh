"""Read-only comparison of task facts and the workflows responsible for them."""

import asyncio
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal

from dbos import WorkflowStatusString as Workflow
from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, raiseload

from .admin_tasks import is_archive
from .logging import failure
from .platform.dispatch import (
    ACTIVE_WORKFLOWS,
    APPLICATION,
    VERSION,
    WORKFLOW_FAILURES,
    close_workflow_id,
)
from .platform.tasks import Tasks
from .platform.views import task_activity
from .storage import (
    Operation,
    PendingAction,
    SandboxBinding,
    Task,
    TaskInput,
    now_utc,
    utc,
)

Severity = Literal["normal", "notice", "warning", "unavailable"]
OperationState = Literal["none", "pending", "unknown", "acknowledged"]
SandboxState = Literal["none", "bound", "closing"]
type CloseCandidates = dict[str, list[tuple[str, str]]]


class WorkflowCheck(BaseModel):
    id: str
    status: str
    app_version: str | None
    updated_at: datetime | None


class RuntimeDiagnostic(BaseModel):
    task_id: str
    status: str
    created_at: datetime
    execution: WorkflowCheck | None
    closing: list[WorkflowCheck]
    pending: dict[str, int]
    operation: OperationState
    sandbox: SandboxState
    model_active: bool
    severity: Severity
    summary: str


class RuntimePage(BaseModel):
    checked_at: datetime
    total: int
    dbos_available: bool
    items: list[RuntimeDiagnostic]


async def runtime_page(
    manager: Tasks, scope: str, offset: int, task_id: str | None
) -> RuntimePage:
    query = (
        select(Task)
        .join(TaskInput, TaskInput.task_id == Task.id)
        .where(Task.admin_hidden_at.is_(None), ~is_archive())
    )
    if scope == "active":
        query = query.where(Task.outcome.is_(None))
    if task_id:
        query = query.where(Task.id == task_id)
    async with manager.db.sessions() as session:
        total = await session.scalar(query.with_only_columns(func.count(Task.id)))
        page = (
            query.options(
                raiseload("*"),
                load_only(
                    Task.id,
                    Task.root_id,
                    Task.workflow_version_id,
                    Task.owner_id,
                    Task.conversation_id,
                    Task.created_at,
                    Task.started_at,
                    Task.stop_requested_at,
                    Task.finished_at,
                    Task.outcome,
                    Task.pause_id,
                    Task.revision,
                    raiseload=True,
                ),
            )
            .order_by(Task.created_at.desc(), Task.id)
            .offset(offset)
            .limit(50)
        )
        tasks = list(await session.scalars(page))
        closing = await _close_candidates(session, tasks)
    ids = {t.id for t in tasks}
    ids.update(wid for pairs in closing.values() for pair in pairs for wid in pair)
    # The SDK uses its own pool. Never hold a business connection across this call.
    checks = await _workflows(manager, ids)
    items = []
    if tasks:
        async with manager.db.sessions() as session:
            items = await _compare(session, manager, tasks, closing, checks)
    return RuntimePage(
        checked_at=now_utc(),
        total=total or 0,
        items=items,
        dbos_available=checks is not None,
    )


async def _close_candidates(
    session: AsyncSession, tasks: list[Task]
) -> CloseCandidates:
    """Look up each task's own cleanup and, before it starts, the initiating stop."""
    stopped = [t for t in tasks if t.stop_requested_at]
    if not stopped:
        return {}
    parents = {
        (owner, cid, root, tid): (parent, requested)
        for owner, cid, root, tid, parent, requested in await session.execute(
            select(
                Task.owner_id,
                Task.conversation_id,
                Task.root_id,
                Task.id,
                Task.parent_id,
                Task.stop_requested_at,
            ).where(
                Task.root_id.in_({t.root_id for t in stopped}),
                Task.stop_requested_at.is_not(None),
                Task.admin_hidden_at.is_(None),
            )
        )
    }
    candidates = {}
    for task in stopped:
        branch = []
        tid = task.id
        while tid and tid not in branch:
            entry = parents.get(
                (task.owner_id, task.conversation_id, task.root_id, tid)
            )
            if (
                not entry
                or not entry[1]
                or (task.finished_at and entry[1] > task.finished_at)
            ):
                break
            branch.append(tid)
            tid = entry[0]
        # A second, wider stop may also be covering an unfinished subtree.
        candidates[task.id] = [
            (close_workflow_id(i, task.id), close_workflow_id(i)) for i in branch
        ]
    return candidates


async def _workflows(manager: Tasks, ids: set[str]) -> dict[str, WorkflowCheck] | None:
    if not ids:  # DBOS treats an empty ID filter as an unbounded list.
        return {}
    if manager.client is None:
        return None
    try:
        async with asyncio.timeout(3):
            results = await manager.client.list_workflows_async(
                workflow_ids=sorted(ids),
                name=["execute_task", "close_tasks"],
                application_name=APPLICATION,
                load_input=False,
                load_output=False,
            )
        return {
            w.workflow_id: WorkflowCheck(
                id=w.workflow_id,
                status=w.status,
                app_version=w.app_version,
                updated_at=datetime.fromtimestamp(w.updated_at / 1000, UTC)
                if w.updated_at is not None
                else None,
            )
            for w in results
            if w.workflow_id in ids
            and w.name
            == ("close_tasks" if w.workflow_id.startswith("close/") else "execute_task")
        }
    except Exception as exc:
        failure("admin.runtime", exc)
        return None


async def _compare(
    session: AsyncSession,
    manager: Tasks,
    tasks: list[Task],
    candidates: CloseCandidates,
    checks: dict[str, WorkflowCheck] | None,
) -> list[RuntimeDiagnostic]:
    ids = [t.id for t in tasks]
    workflows = checks or {}
    pending: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    expired = set()
    now = now_utc()
    for tid, pid, kind, deadline in await session.execute(
        select(
            PendingAction.task_id,
            PendingAction.pause_id,
            PendingAction.kind,
            PendingAction.deadline,
        ).where(PendingAction.task_id.in_(ids), PendingAction.resolved_at.is_(None))
    ):
        pending[tid, pid][kind] += 1
        if deadline and utc(deadline) <= now:
            expired.add((tid, pid))
    # Any unacknowledged call takes precedence over historical acknowledgements.
    receipts = (
        select(
            Operation.task_id,
            (func.count() == func.count(Operation.acknowledged_at)).label("ack"),
        )
        .where(Operation.task_id.in_(ids), Operation.receipt.is_(None))
        .group_by(Operation.task_id)
        .subquery()
    )
    # DBOS and SQL have distinct snapshots. Recheck the task revision alongside
    # slot and receipt facts, so a concurrent settlement cannot raise an alarm.
    query = (
        select(
            Task.id,
            Task.revision,
            SandboxBinding.generation,
            SandboxBinding.evidence["closing"].as_boolean(),
            receipts.c.ack,
        )
        .outerjoin(
            SandboxBinding,
            and_(
                SandboxBinding.task_id == Task.id, SandboxBinding.released_at.is_(None)
            ),
        )
        .outerjoin(receipts, receipts.c.task_id == Task.id)
        .where(Task.id.in_(ids), Task.admin_hidden_at.is_(None))
    )
    facts = {
        tid: (rev, generation, sealing, ack)
        for tid, rev, generation, sealing, ack in await session.execute(query)
    }
    items = []
    for t in tasks:
        if t.id not in facts:
            continue
        revision, generation, sealing, ack = facts[t.id]
        execution = workflows.get(t.id)
        closing = [
            w
            for own, start in candidates.get(t.id, [])
            if (w := workflows.get(own) or workflows.get(start))
        ]
        actions = (
            pending[t.id, t.pause_id] if t.pause_id and t.status == "waiting" else {}
        )
        sandbox: SandboxState = (
            "none" if generation is None else "closing" if sealing else "bound"
        )
        operation: OperationState = "none"
        if ack:
            operation = "acknowledged"
        elif ack is False:
            active = t.status == "running" and (
                execution is None or execution.status in ACTIVE_WORKFLOWS
            )
            operation = "pending" if active else "unknown"
        activity = task_activity(
            manager, t, actions, bool(actions.keys() & {"wait", "join"})
        )
        if revision != t.revision:
            severity, summary = "notice", "核对期间任务有变化，请刷新。"
        elif checks is None:
            severity, summary = "unavailable", "暂时无法读取 DBOS，保留任务记录。"
        else:
            severity, summary = _diagnosis(
                t,
                execution,
                closing,
                sandbox,
                operation,
                activity,
                (t.id, t.pause_id) in expired,
                now,
            )
        items.append(
            RuntimeDiagnostic(
                task_id=t.id,
                status=t.status,
                created_at=utc(t.created_at),
                execution=execution,
                closing=closing,
                pending=actions,
                operation=operation,
                sandbox=sandbox,
                model_active=not t.workflow_version_id and t.id in manager.active_runs,
                severity=severity,
                summary=summary,
            )
        )
    return items


_ACTIVITY = {
    "accepted": "等待工作流接手。",
    "waiting_review": "等待用户核实操作结果，请勿重复执行。",
    "waiting_approval": "等待用户审批。",
    "waiting_user": "等待用户回答。",
    "waiting_dependency": "等待其他任务完成。",
    "waiting_sandbox": "等待沙盒名额。",
    "executing": "本机正在执行智能体或工具。",
    "saving": "正在保存本轮结果。",
    "awaiting_capacity": "等待本机执行名额。",
}


def _diagnosis(
    task: Task,
    execution: WorkflowCheck | None,
    closing: list[WorkflowCheck],
    sandbox: SandboxState,
    operation: OperationState,
    activity: str,
    expired: bool,
    now: datetime,
) -> tuple[Severity, str]:
    if task.outcome:
        if sandbox != "none":
            return "warning", "任务已结束，沙盒仍有未释放的绑定。"
        if operation == "unknown":
            return "warning", "任务已结束，仍有未核实的操作，请先查证回执。"
        if not execution:
            return "notice", "任务已结束，工作流记录缺失或已清理。"
        # Revoking the claim may let execute_task return before DBOS cancels
        # it. Cancellation leaves an already successful workflow untouched.
        expected = {Workflow.SUCCESS.value}
        if task.outcome == "cancelled":
            expected.add(Workflow.CANCELLED.value)
        if execution.status not in expected:
            if (
                execution.status in ACTIVE_WORKFLOWS
                and task.finished_at
                and now - utc(task.finished_at) < timedelta(seconds=90)
            ):
                return "notice", "任务已结算，等待工作流写入最终状态。"
            return "warning", "任务已结算，执行工作流的状态与预期不一致。"
        if any(w.status in WORKFLOW_FAILURES for w in closing):
            return "warning", "任务已结算，关联的停止工作流出现故障。"
        return "normal", "任务已结算。"

    stopping = task.status == "cancelling"
    responsible = closing if stopping else ([execution] if execution else [])
    if not responsible:
        return "warning", "未查到停止工作流。" if stopping else "未查到执行工作流。"
    active = [w for w in responsible if w.status in ACTIVE_WORKFLOWS]
    if not active:
        name = "停止" if stopping else "执行"
        states = {w.status for w in responsible}
        if Workflow.MAX_RECOVERY_ATTEMPTS_EXCEEDED.value in states:
            reason = "已耗尽恢复次数"
        elif Workflow.ERROR.value in states:
            reason = "出错"
        elif Workflow.CANCELLED.value in states:
            reason = "被取消"
        else:
            reason = "已完成"
        return "warning", f"{name}工作流{reason}，任务仍未结算。"
    if all(w.status == Workflow.SUSPENDED.value for w in active):
        return "warning", "DBOS 已挂起工作流，需核查挂起原因。"
    if all(w.app_version and w.app_version != VERSION for w in active):
        return "warning", f"工作流绑定了其他版本，当前版本 {VERSION} 无法接手。"
    if sandbox == "closing":
        return "notice", "沙盒尚未确认退出，仍保留名额。"
    if stopping:
        return "normal", "正在停止，等待执行和资源清理结束。"
    if expired:
        return "notice", "待办已到期，等待工作流处理。"
    if activity not in _ACTIVITY:
        return "notice", "工作流尚未结束，正在切换阶段或等待恢复，请刷新核对。"
    return "normal", _ACTIVITY[activity]
