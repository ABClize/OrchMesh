"""A pause contains all unresolved calls from one model response.

The root row serializes edits to the wait graph. A notification is only a hint
to inspect this table. It never carries an answer or authorizes a new turn.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic_ai import DeferredToolRequests
from pydantic_ai_harness.ask_user import (
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    Question,
    ask_user_result,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Operation, PendingAction, Task, now_utc, utc
from .coordination import (
    Claim,
    ResultUnavailable,
    ancestors,
    locked_task,
    same_tree,
    status,
)
from .dispatch import Dispatch
from .interactions import Acknowledgement, Answers, Approval
from .operations import unknown_result


@dataclass(frozen=True)
class Action:
    call_id: str
    kind: Literal["wait", "question", "review", "join", "approval"]
    payload: dict


def deferred_actions(output: DeferredToolRequests) -> list[Action]:
    pending = []
    for call in output.approvals:
        proposal = output.metadata.get(call.tool_call_id, {}).get("proposal")
        if (
            not isinstance(proposal, dict)
            or not call.tool_name.startswith("mcp__")
            or proposal.get("tool") != call.tool_name
        ):
            raise ValueError("Missing verified approval proposal")
        pending.append(Action(call.tool_call_id, "approval", proposal))
    for call in output.calls:
        key = call.tool_call_id
        meta = output.metadata.get(key, {})
        if call.tool_name == "ask_user_question":
            req = AskUserRequest.from_tool_call(call)
            pending.append(
                Action(
                    key,
                    "question",
                    {"questions": [q.model_dump(mode="json") for q in req.questions]},
                )
            )
        elif call.tool_name in ("wait_for_tasks", "get_task_result"):
            wait = meta.get("wait")
            if not isinstance(wait, dict):
                raise ValueError("Missing validated wait targets")
            if call.tool_name == "get_task_result":
                if (
                    not isinstance(wait.get("collect"), dict)
                    or len(wait.get("task_ids", ())) != 1
                    or wait.get("mode") != "all"
                ):
                    raise ValueError("Missing validated collection")
            elif "collect" in wait:
                raise ValueError("Unexpected collection")
            pending.append(Action(key, "wait", wait))
        elif meta.get("operation_id"):
            pending.append(
                Action(
                    key,
                    "review",
                    {"operation_id": meta["operation_id"], "tool": call.tool_name},
                )
            )
        else:
            raise ValueError("Unexpected deferred tool")
    return pending


async def clock(session: AsyncSession) -> datetime:
    if session.get_bind().dialect.name == "postgresql":
        return (await session.execute(select(func.clock_timestamp()))).scalar_one()
    return now_utc()


def resolve(row: PendingAction, at: datetime, **value) -> None:
    if row.resolved_at:
        raise ValueError("This action was already settled")
    row.resolution = value
    row.resolved_at = at


def _satisfied(mode: str | None, targets: list[str], done: set[str]) -> bool:
    return (any if mode == "any" else all)(target in done for target in targets)


def try_wait(row: PendingAction, tree: dict[str, Task], at: datetime) -> bool:
    ids = row.depends_on
    if "collect" in row.payload:
        target = tree.get(ids[0]) if ids and len(ids) == 1 else None
        if not target or (target.sharing_closed_at and target.parent_id != row.task_id):
            resolve(row, at, result=ResultUnavailable().as_result())
            return True
    if not ids or any(tid not in tree for tid in ids):
        resolve(row, at, result={"error": "请指定本次协作中的任务。"})
        return True
    if row.task_id in ids or ancestors(tree[row.task_id], tree).intersection(ids):
        resolve(row, at, result={"error": "不能等待自己或上级任务，以免循环等待。"})
        return True
    done = {tid for tid in ids if tree[tid].outcome}
    if not _satisfied(row.wait_mode, ids, done):
        return False
    resolve(row, at, result={"tasks": [status(tree[tid]) for tid in ids]})
    return True


async def _can_finish_before(
    session: AsyncSession, tree: dict[str, Task], caller: str
) -> set[str]:
    """Find possible exits while the caller is blocked. Only try_wait wakes tasks."""
    # Parents must finish every child, even before their explicit join.
    waits: dict[str, list[tuple[str | None, list[str]]]] = {tid: [] for tid in tree}
    for t in tree.values():
        if t.parent_id in tree and not t.outcome:
            waits[t.parent_id].append(("all", [t.id]))
    rows = await session.scalars(
        select(PendingAction).where(
            PendingAction.task_id.in_(tree),
            PendingAction.resolved_at.is_(None),
            PendingAction.kind == "wait",
        )
    )
    for row in rows:
        task = tree[row.task_id]
        if task.status == "waiting" and row.pause_id == task.pause_id:
            waits[task.id].append((row.wait_mode, row.depends_on or []))

    # All pending calls must resolve, but each any-group only needs one exit.
    possible = {tid for tid, task in tree.items() if task.outcome}
    while True:
        more = {
            tid
            for tid, groups in waits.items()
            if tid != caller
            and tid not in possible
            and all(_satisfied(mode, ids, possible) for mode, ids in groups)
        }
        if not more:
            return possible
        possible.update(more)


def _shared_question(task: Task, tree: dict[str, Task]) -> bool:
    # A private subtask can still feed an ancestor's shared delivery.
    return any(
        not tree[tid].sharing_closed_at
        and tree[tid].inputs.request_body.get("share_as")
        for tid in {task.id, *ancestors(task, tree)}
    )


async def pause(
    session: AsyncSession,
    token: Claim,
    actions: list[Action],
    *,
    question_timeout: int = 86400,
    approval_timeout: int = 900,
) -> str:
    if not actions or len({a.call_id for a in actions}) != len(actions):
        raise ValueError("Expected a non-empty set of distinct deferred calls")
    task = await locked_task(session, token.task_id)
    token.verify(task)
    tree = {t.id: t for t in await session.scalars(same_tree(task))}
    possible = None
    at = await clock(session)
    pid = str(uuid.uuid4())
    task.pause_id = pid
    proposals: set[str] = set()
    for action in actions:
        data = action.payload
        pending = PendingAction(
            task_id=task.id,
            pause_id=pid,
            call_id=action.call_id,
            kind=action.kind,
            payload=data,
        )
        if action.kind == "question":
            pending.payload = {**data, "shared": _shared_question(task, tree)}
            pending.deadline = at + timedelta(seconds=question_timeout)
        elif action.kind == "approval":
            pending.deadline = at + timedelta(seconds=approval_timeout)
            fingerprint = data["fingerprint"]
            if fingerprint in proposals:
                resolve(pending, at, closed="duplicate")
            proposals.add(fingerprint)
        elif action.kind == "review":
            operation = await session.get(Operation, (task.id, data["operation_id"]))
            if not operation:
                raise ValueError("Missing operation")
            if operation.acknowledged_at is not None:
                resolve(pending, at, result=unknown_result())
            elif operation.receipt is not None:
                resolve(pending, at, result=operation.receipt["result"])
        else:
            ids = list(dict.fromkeys(data["task_ids"]))
            pending.depends_on = ids
            pending.wait_mode = data["mode"]
            if not try_wait(pending, tree, at):
                if possible is None:
                    possible = await _can_finish_before(session, tree, task.id)
                if not _satisfied(pending.wait_mode, ids, possible):
                    if action.kind == "join":
                        raise ValueError("Invalid creation tree")
                    resolve(
                        pending, at, result={"error": "这会造成循环等待，请调整分工。"}
                    )
        session.add(pending)
    return pid


async def notify_waiters(
    session: AsyncSession, dispatch: Dispatch, task: Task, at: datetime
) -> None:
    await session.flush()
    query = select(PendingAction).where(
        PendingAction.resolved_at.is_(None),
        PendingAction.kind.in_(("wait", "join")),
        PendingAction.task_id.in_(same_tree(task).with_only_columns(Task.id)),
    )
    if session.get_bind().dialect.name == "postgresql":
        query = query.where(PendingAction.depends_on.contains([task.id]))
    rows = [r for r in await session.scalars(query) if task.id in (r.depends_on or ())]
    if not rows:
        return
    tree = {t.id: t for t in await session.scalars(same_tree(task))}
    recipients = set()
    for row in rows:
        caller = tree[row.task_id]
        if (
            caller.status == "waiting"
            and caller.pause_id == row.pause_id
            and try_wait(row, tree, at)
        ):
            recipients.add((caller.id, row.pause_id))
    for tid, _ in recipients:
        tree[tid].revision += 1
    await dispatch.wake(session, recipients, f"ended/{task.id}")


async def _close_sharing(
    session: AsyncSession, task: Task, at: datetime
) -> set[tuple[str, str]]:
    """Keep the creator chain, release borrowers waiting to collect its work."""
    tree = {t.id: t for t in await session.scalars(same_tree(task))}
    restricted = {task.id, *ancestors(task, tree)} - {task.root_id}
    for tid in restricted:
        if not tree[tid].sharing_closed_at:
            tree[tid].sharing_closed_at = at

    # The root lock also serializes admission of new waiters. A collection
    # registered later meets the same denial in try_wait at pause time.
    rows = await session.scalars(
        select(PendingAction).where(
            PendingAction.task_id.in_(tree),
            PendingAction.resolved_at.is_(None),
            PendingAction.kind.in_(("question", "wait")),
        )
    )
    wake = set()
    for row in rows:
        caller = tree[row.task_id]
        if caller.pause_id != row.pause_id or caller.status != "waiting":
            continue
        if row.kind == "question":
            if row.payload.get("shared") and not _shared_question(caller, tree):
                row.payload = {**row.payload, "shared": False}
                caller.revision += 1
        elif (
            "collect" in row.payload
            and restricted.intersection(row.depends_on or ())
            and try_wait(row, tree, at)
        ):
            wake.add((caller.id, row.pause_id))
            caller.revision += 1
    return wake


def question_result(row: PendingAction, answers: Answers):
    try:
        request = AskUserRequest(
            id=row.call_id,
            questions=tuple(
                Question.model_validate(q) for q in row.payload["questions"]
            ),
        )
        response = AskUserResponse(
            answers=tuple(
                AskUserAnswer(
                    header=a.id, selected=tuple(a.selected), custom_answer=a.custom
                )
                for a in answers.answers
            )
        )
        return ask_user_result(request, response)
    except ValueError:
        raise HTTPException(422, "请按原问题完整作答。") from None


async def answer_action(
    service,
    owner: uuid.UUID,
    tid: str,
    pid: str,
    call_id: str,
    body: Answers | Approval | Acknowledgement,
) -> None:
    async with service.db.sessions.begin() as session:
        await submit_action(session, service, owner, tid, pid, call_id, body)


async def submit_action(
    session: AsyncSession,
    service: Dispatch,
    owner: uuid.UUID,
    tid: str,
    pid: str,
    call_id: str,
    body: Answers | Approval | Acknowledgement,
    *,
    relayed_by: str | None = None,
) -> None:
    """A relay and its operation receipt must commit alongside the original wake."""
    if relayed_by and (not isinstance(body, Answers) or body.share_answer):
        raise HTTPException(403, "只能转交普通问题的私有回答。")
    task = await locked_task(session, tid, owner)
    row = await session.get(PendingAction, (tid, pid, call_id), populate_existing=True)
    if not row or row.kind not in ("question", "approval", "review"):
        raise HTTPException(409, "当前没有这项待办。")
    if row.kind != body.kind:
        raise HTTPException(422, "答复与待办类型不符。")
    answer = body.model_dump(exclude_none=True)
    if row.resolved_at:
        if not relayed_by and (row.resolution or {}).get("answer") == answer:
            return
        raise HTTPException(409, "待办已结束或之前的回答不同。")
    if task.status != "waiting" or task.pause_id != pid:
        raise HTTPException(409, "任务已不在等待这项答复。")
    at = await clock(session)
    if row.deadline and utc(row.deadline) <= at:
        raise HTTPException(409, "待办已超时。")
    decision: dict = {"answer": answer}
    if relayed_by:
        decision["relayed_by"] = relayed_by
    else:
        decision["answered_by"] = str(owner)
    if isinstance(body, Answers):
        decision["result"] = question_result(row, body)
        if body.share_answer and not row.payload.get("shared", False):
            raise HTTPException(409, "此问题不再共享，请刷新后重新作答。")
    elif isinstance(body, Acknowledgement):
        op = await session.get(Operation, (tid, row.payload["operation_id"]))
        if not op or op.receipt is not None or op.acknowledged_at is not None:
            raise HTTPException(409, "操作状态已经变化。")
        op.acknowledged_at = at
        decision["result"] = unknown_result()
    resolve(row, at, **decision)
    task.revision += 1
    recipients = {(tid, pid)}
    # A denial reason is also user text delivered to the model.
    private = (isinstance(body, Answers) and not body.share_answer) or (
        isinstance(body, Approval) and bool(body.reason)
    )
    if task.parent_id and private:
        recipients.update(await _close_sharing(session, task, at))
    await service.wake(session, recipients, f"answer/{tid}/{pid}/{call_id}")
