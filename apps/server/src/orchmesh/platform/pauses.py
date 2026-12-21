"""A pause contains all unresolved calls from one model response.

The root row serializes edits to the wait graph. A notification is only a hint
to inspect this table. It never carries an answer or authorizes a new turn.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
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
from .coordination import Claim, locked_task, same_tree, status
from .dispatch import Dispatch


@dataclass(frozen=True)
class Action:
    call_id: str
    kind: Literal["wait", "question", "review", "join"]
    payload: dict


def deferred_actions(output: DeferredToolRequests) -> list[Action]:
    if output.approvals:
        raise ValueError("Unexpected approval request")
    pending = []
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
        elif call.tool_name == "wait_for_tasks":
            wait = meta.get("wait")
            if not isinstance(wait, dict):
                raise ValueError("Missing validated wait targets")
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


def try_wait(row: PendingAction, tree: dict[str, Task], at: datetime) -> bool:
    ids = row.depends_on
    if not ids or any(tid not in tree for tid in ids):
        resolve(row, at, result={"error": "请指定本次协作中的任务。"})
        return True
    targets = [tree[k] for k in ids]
    done = any if row.wait_mode == "any" else all
    if not done(t.outcome is not None for t in targets):
        return False
    resolve(row, at, result={"tasks": [status(t) for t in targets]})
    return True


async def wait_graph(session, tree: dict[str, Task]) -> dict[str, set[str]]:
    graph = {key: set() for key in tree}
    for t in tree.values():
        if t.parent_id in graph and not t.outcome:
            graph[t.parent_id].add(t.id)
    rows = await session.scalars(
        select(PendingAction).where(
            PendingAction.task_id.in_(tree),
            PendingAction.resolved_at.is_(None),
            PendingAction.kind.in_(("wait", "join")),
        )
    )
    for row in rows:
        if row.pause_id == tree[row.task_id].pause_id:
            graph[row.task_id].update(
                k for k in row.depends_on or [] if k in tree and not tree[k].outcome
            )
    return graph


async def pause(
    session: AsyncSession,
    token: Claim,
    actions: list[Action],
    *,
    question_timeout: int = 86400,
) -> str:
    if not actions or len({a.call_id for a in actions}) != len(actions):
        raise ValueError("Expected a non-empty set of distinct deferred calls")
    task = await locked_task(session, token.task_id)
    token.verify(task)
    tree = {t.id: t for t in await session.scalars(same_tree(task))}
    graph = await wait_graph(session, tree)
    at = await clock(session)
    pid = str(uuid.uuid4())
    task.pause_id = pid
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
            pending.deadline = at + timedelta(seconds=question_timeout)
        elif action.kind == "review":
            operation = await session.get(Operation, (task.id, data["operation_id"]))
            if not operation:
                raise ValueError("Missing operation")
            if operation.receipt is not None:
                resolve(pending, at, result=operation.receipt["result"])
        else:
            pending.depends_on = list(dict.fromkeys(data["task_ids"]))
            pending.wait_mode = data["mode"]
            if not try_wait(pending, tree, at):
                before = graph[task.id]
                graph[task.id] = before.union(
                    k for k in (pending.depends_on or []) if not tree[k].outcome
                )
                try:
                    TopologicalSorter(graph).prepare()
                except CycleError:
                    graph[task.id] = before
                    if action.kind == "join":
                        raise ValueError("Invalid creation tree") from None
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


class Choice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    selected: list[str] = Field(default_factory=list, max_length=32)
    custom: str | None = Field(default=None, max_length=16000)


class Answers(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answers: list[Choice] = Field(min_length=1, max_length=32)


def validate_answer(row: PendingAction, body: dict) -> dict:
    try:
        answers = Answers.model_validate(body)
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
        return {
            "answer": answers.model_dump(),
            "result": ask_user_result(request, response),
        }
    except ValueError:
        raise HTTPException(422, "请按题目要求完整作答。") from None


async def answer_action(
    service, owner: uuid.UUID, tid: str, pid: str, call_id: str, body: dict
) -> None:
    async with service.db.sessions.begin() as session:
        task = await locked_task(session, tid, owner)
        row = await session.get(PendingAction, (tid, pid, call_id))
        if not row or row.kind not in ("question", "review"):
            raise HTTPException(409, "当前没有这项待办。")
        if row.kind == "question":
            value = validate_answer(row, body)
        else:
            if body != {"acknowledge": True} or body["acknowledge"] is not True:
                raise HTTPException(422, "请确认已知晓操作结果无法核实。")
            value = {
                "answer": body,
                "result": {
                    "unknown": True,
                    "message": "操作结果无法核实。用户已知悉，不得重发。",
                },
            }
        if row.resolved_at:
            if (row.resolution or {}).get("answer") == value["answer"]:
                return
            raise HTTPException(409, "待办已结束或之前的回答不同。")
        if task.status != "waiting" or task.pause_id != pid:
            raise HTTPException(409, "任务已不在等待这项答复。")
        at = await clock(session)
        if row.deadline and utc(row.deadline) <= at:
            raise HTTPException(409, "提问已超时。")
        if row.kind == "review":
            op = await session.get(Operation, (tid, row.payload["operation_id"]))
            if not op or op.receipt is not None:
                raise HTTPException(409, "操作状态已经变化。")
            op.receipt = {"result": value["result"], "acknowledged": True}
        resolve(row, at, **value)
        task.revision += 1
        await service.wake(session, [(tid, pid)], f"answer/{call_id}")
