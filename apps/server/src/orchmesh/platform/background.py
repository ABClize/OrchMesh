"""Independent assignments and their return to the originating chat."""

import re
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ..model_registry import lock_model_catalog
from ..prompt_settings import read_prompts
from ..storage import Conversation, PendingAction, Task, TaskInput, User
from . import workflow_catalog
from .admission import (
    ExecutionSpec,
    Submission,
    conversation_model,
    create_task,
    owned_conversation,
)
from .coordination import Claim, authorized, locked_task
from .dispatch import Dispatch
from .interactions import Answers
from .operations import apply_local, identity
from .pauses import submit_action
from .publication import active_agent, live_version
from .tool_errors import PlatformToolError


def can_dispatch(task: Task) -> bool:
    return (
        task.kind == "chat"
        and not task.legacy
        and not task.trial
        and not task.definition.get("skill_trial")
        and "collaboration" in task.definition.get("tools", [])
    )


async def start(
    service,
    token: Claim,
    key: str,
    request: Submission | workflow_catalog.WorkflowRequest,
    title: str | None = None,
) -> dict:
    """Use the same receipt and transaction as a normal delegation, without a join."""

    async def assign(session: AsyncSession, actor: Task, data: dict) -> dict:
        count = await session.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.owner_id == actor.owner_id,
                Task.conversation_id == actor.conversation_id,
                Task.background_for.is_not(None),
                (Task.outcome.is_(None) | (Task.background_for == actor.id)),
            )
        )
        if (count or 0) >= actor.inputs.execution_spec["max_tasks_per_root"]:
            raise HTTPException(409, "后台任务已达到上限，请等待已有任务结束。")
        if isinstance(request, workflow_catalog.WorkflowRequest):
            job = await workflow_catalog.admit(session, service, actor, request, title)
            name = job.inputs.execution_spec["agent_name"]
            return {
                "task_id": job.id,
                "name": name,
                "background": True,
                "status": "accepted",
                "executor": {
                    "kind": "workflow",
                    "id": job.workflow_id,
                    "version_id": job.workflow_version_id,
                    "name": name,
                },
            }
        job = await create_task(
            session,
            service.settings,
            service,
            chat,
            request,
            key=str(uuid.uuid4()),
            background_from=actor,
            background_title=title,
        )
        return {
            "task_id": job.id,
            "name": job.inputs.execution_spec["agent_name"],
            "background": True,
        }

    async with service.db.sessions.begin() as session:
        chat = await owned_conversation(session, token.owner, token.conversation_id)
        actor = await authorized(session, token, collaboration=True)
        if (
            not can_dispatch(actor)
            or chat.skill_trial
            or chat.trial_revision is not None
        ):
            raise HTTPException(403, "只有正式对话的主助手可以安排后台任务。")
        workflow = isinstance(request, workflow_catalog.WorkflowRequest)
        if (
            isinstance(request, Submission)
            and request.version_id
            and not request.agent_id
        ):
            raise HTTPException(422, "指定版本时需要提供助手 ID。")
        return await apply_local(
            session,
            actor,
            key,
            "start_background_workflow" if workflow else "start_background_task",
            {**request.model_dump(mode="json"), "title": title},
            assign,
        )


async def in_progress(
    session: AsyncSession, actor: Task, offset: int = 0
) -> list[dict]:
    """A follow-up can refer to earlier work without inheriting worker history."""
    rows = await session.execute(
        select(
            Task.id,
            Task.status,
            TaskInput.execution_spec["agent_name"].as_string(),
            TaskInput.request_body["background_title"].as_string(),
            func.substr(TaskInput.request_body["prompt"].as_string(), 1, 240),
        )
        .join(TaskInput, TaskInput.task_id == Task.id)
        .where(
            Task.owner_id == actor.owner_id,
            Task.conversation_id == actor.conversation_id,
            Task.background_for.is_not(None),
            Task.outcome.is_(None),
        )
        .order_by(Task.created_at.desc(), Task.id)
        .offset(offset)
        .limit(12)
    )
    return [
        {
            "task_id": tid,
            "status": status,
            "name": name,
            "title": title,
            "assignment": brief,
        }
        for tid, status, name, title, brief in rows
    ]


async def report_ready(session: AsyncSession, dispatch: Dispatch, tid: str) -> None:
    """Deliver committed outcomes in a separate, replayable DBOS transaction."""
    await lock_model_catalog(session)
    chat = await session.scalar(
        select(Conversation)
        .options(defer(Conversation.legacy_messages))
        .join(Task, Task.conversation_id == Conversation.id)
        .where(
            Task.id == tid,
            Task.owner_id == Conversation.user_id,
            Task.parent_id.is_(None),
            Task.outcome.is_not(None),
            Conversation.archived.is_(False),
            Conversation.legacy.is_(False),
        )
        .with_for_update(of=Conversation)
    )
    if chat is None:
        return
    # Check both pending results and the foreground *after* taking the same
    # lock as user admission. Another workflow may already have delivered them.
    owner, cid = chat.user_id, chat.id
    scope = select(Task).where(Task.owner_id == owner, Task.conversation_id == cid)
    pending = list(
        await session.scalars(
            scope.where(
                Task.background_for.is_not(None),
                Task.outcome.is_not(None),
                Task.reported_by.is_(None),
            )
            .order_by(Task.finished_at, Task.id)
            .limit(4)
        )
    )
    if not pending:
        return
    last = await session.scalar(
        scope.where(Task.foreground)
        .order_by(Task.created_at.desc(), Task.id.desc())
        .limit(1)
    )
    if not last or not last.outcome:
        return

    await _admit_report(session, dispatch, chat, last, pending)


def raw_report(task: Task) -> str:
    if not task.outcome:
        raise ValueError("Only settled tasks can be reported")
    labels = {
        "succeeded": "已完成",
        "failed": "失败",
        "cancelled": "已停止",
        "expired": "已超时",
    }
    text = (task.resolution or {}).get("summary")
    if task.workflow_version_id and not text:
        text = task.error
    heading = f"{task.inputs.execution_spec['agent_name']} · {labels[task.outcome]}"
    return f"{heading}\n\n{text}" if text else heading


async def _admit_report(
    session: AsyncSession,
    dispatch: Dispatch,
    chat: Conversation,
    last: Task,
    pending: list[Task],
) -> None:
    """Pin current review policy and inherit only the foreground history cursor."""
    settings = dispatch.settings
    body: dict = {
        "prompt": "后台任务回报",
        "report_sources": [item.id for item in pending],
    }
    # Only complete public results can be interpreted. Preserve exact notices for
    # private answers, truncated output, cancellations and unconfirmed operations.
    fixed = []
    reviewable = []
    for job in pending:
        if not job.workflow_version_id:
            continue
        summary = (job.resolution or {}).get("summary") or ""
        if (
            job.outcome == "succeeded"
            and 0 < len(summary) <= 6000
            and not any(
                step.get("private_to_caller")
                for step in (job.workflow_steps or {}).values()
            )
        ):
            reviewable.append(job)
        else:
            fixed.append(raw_report(job))
    if reviewable:
        body["review_workflows"] = [job.id for job in reviewable]
    if fixed:
        body["workflow_report"] = "\n\n".join(fixed)
        body["workflow_only"] = len(fixed) == len(pending)
    try:
        user = await session.get(User, chat.user_id)
        if not user or not user.is_active:
            raise HTTPException(403, "Account unavailable")
        prompts = read_prompts(settings)
        model = conversation_model(settings, chat)
        platform = prompts.platform
        if chat.agent_id:
            agent = await active_agent(session, chat.agent_id)
            version = await live_version(session, agent, chat.agent_version)
            version_id = version.id
            name, instructions = (
                version.definition["name"],
                version.definition["instructions"],
            )
        else:
            version_id = "assistant-v1"
            name, instructions = "OrchMesh", prompts.assistant
    except (HTTPException, ValueError, OSError):
        # A withdrawn reviewer or an unavailable model cannot consume the
        # result. Keep a visible delivery with no executable configuration.
        body["review_error"] = "当前助手或模型不可用，已保留后台任务结果。"
        version_id, name, instructions, platform, model = None, "OrchMesh", "", "", {}
    prior = last.resolution or {}
    spec = ExecutionSpec(
        trial=False,
        agent_id=chat.agent_id if version_id else None,
        agent_name=name,
        definition={"name": name, "instructions": instructions, "tools": []},
        platform_prompt=platform,
        model=model,
        run_timeout=settings.run_timeout,
        max_tasks_per_root=settings.max_tasks_per_root,
        task_request_limit=1,
        search=None,
        grants=[],
        mcps=[],
        checkpoint=prior.get("checkpoint"),
        source_session=prior.get("source_session"),
    )
    tid = str(uuid.uuid4())
    report = Task(
        id=tid,
        root_id=tid,
        owner_id=chat.user_id,
        conversation_id=chat.id,
        request_key=str(uuid.uuid4()),
        is_report=True,
        version_id=version_id,
        inputs=TaskInput(
            request_body=body,
            execution_spec=spec.model_dump(mode="json"),
            session_key=str(uuid.uuid4()),
            start_after_entry=prior.get("head"),
        ),
    )
    for job in pending:
        job.reported_by = tid
    session.add(report)
    await dispatch.enqueue(session, "execute_task", tid, tid)


async def report_sources(session: AsyncSession, report: Task) -> list[Task]:
    rows = await session.scalars(
        select(Task)
        .where(
            Task.owner_id == report.owner_id,
            Task.conversation_id == report.conversation_id,
            Task.background_for.is_not(None),
            Task.reported_by == report.id,
            Task.id.in_(report.inputs.request_body["report_sources"]),
            Task.outcome.is_not(None),
        )
        .order_by(Task.finished_at, Task.id)
    )
    return list(rows)


async def reports(session: AsyncSession, report: Task) -> list[dict]:
    """Collect only public summaries. A report ID is not a grant to tool logs."""
    jobs = await report_sources(session, report)
    # Count direct and nested replies without loading the answers themselves.
    counts = await session.execute(
        select(
            Task.root_id,
            func.count(PendingAction.task_id),
            func.count().filter(
                PendingAction.resolution["answered_by"].as_string()
                == str(report.owner_id)
            ),
            func.count().filter(
                PendingAction.resolution["relayed_by"].as_string().is_not(None)
            ),
        )
        .join(PendingAction, PendingAction.task_id == Task.id)
        .where(
            Task.owner_id == report.owner_id,
            Task.conversation_id == report.conversation_id,
            Task.root_id.in_([job.id for job in jobs]),
            PendingAction.kind == "question",
        )
        .group_by(Task.root_id)
    )
    answers = {tid: (asked, direct, relayed) for tid, asked, direct, relayed in counts}
    results = []
    for job in jobs:
        summary = (job.resolution or {}).get("summary") or ""
        flow = {}
        if job.workflow_version_id:
            flow = {
                "workflow_id": job.workflow_id,
                "workflow_version_id": job.workflow_version_id,
                "task_id": job.id,
            }
            summary = (
                summary
                or job.error
                or (
                    "工作流已停止。"
                    if job.outcome == "cancelled"
                    else "工作流未交付结果。"
                )
            )
        asked, direct, relayed = answers.get(job.id, (0, 0, 0))
        results.append(
            {
                **flow,
                "assignment": job.prompt[:1000],
                "title": job.inputs.request_body.get("background_title"),
                "name": job.inputs.execution_spec["agent_name"],
                "status": job.outcome,
                "stopped_by_owner": job.stopped_by_owner,
                "result": summary[:6000],
                "questions_asked": asked,
                "verified_user_answers": direct,
                "relayed_answers": relayed,
                "truncated": len(summary) > 6000 or len(job.prompt) > 1000,
            }
        )
    return results


async def _coordinator(session: AsyncSession, token: Claim) -> Task:
    actor = await authorized(session, token, collaboration=True)
    if not can_dispatch(actor):
        raise PlatformToolError("BACKGROUND_DENIED", "只有原对话的主助手可以跟进。")
    return actor


async def _questions(session: AsyncSession, actor: Task):
    """Only unresolved ordinary questions from active trees in this chat."""
    roots = select(Task.id).where(
        Task.owner_id == actor.owner_id,
        Task.conversation_id == actor.conversation_id,
        Task.background_for.is_not(None),
        Task.outcome.is_(None),
        Task.stop_requested_at.is_(None),
    )
    rows = await session.execute(
        select(Task.root_id, PendingAction)
        .join(PendingAction, PendingAction.task_id == Task.id)
        .where(
            Task.owner_id == actor.owner_id,
            Task.conversation_id == actor.conversation_id,
            Task.root_id.in_(roots),
            Task.pause_id == PendingAction.pause_id,
            Task.stop_requested_at.is_(None),
            PendingAction.kind == "question",
            PendingAction.resolved_at.is_(None),
        )
        .order_by(Task.created_at, PendingAction.call_id)
    )
    for root, row in rows:
        yield root, identity(row.task_id, row.pause_id, row.call_id)[:24], row


async def pending(service, token: Claim, offset: int) -> dict:
    async with service.db.sessions.begin() as session:
        actor = await _coordinator(session, token)
        jobs = await in_progress(session, actor, offset)
        by_id = {job["task_id"]: job for job in jobs}
        for job in jobs:
            job["requests"] = []
        async for root, ref, row in _questions(session, actor):
            if root in by_id:
                by_id[root]["requests"].append(
                    {
                        "request_id": ref,
                        "questions": [
                            {
                                "id": q["header"],
                                "question": q["question"],
                                "multi_select": q.get("multi_select", False),
                                "options": [o["label"] for o in q.get("options", [])],
                            }
                            for q in row.payload["questions"]
                        ],
                    }
                )
        return {
            "tasks": jobs,
            "next_offset": offset + len(jobs) if len(jobs) == 12 else None,
        }


def _quoted(prompt: str, value: str) -> bool:
    """Require verbatim input without cutting a number at either end."""
    if not value.strip() or value not in prompt:
        return False
    if not value[0].isdigit() and not value[-1].isdigit():
        return True
    left = r"(?<![\d−-])(?<!\d[.,])" if value[0].isdigit() else ""
    right = r"(?!\d|[.,]\d)" if value[-1].isdigit() else ""
    return re.search(left + re.escape(value) + right, prompt) is not None


async def relay(
    service, token: Claim, key: str, request_id: str, answers: Answers
) -> dict:
    async def submit(session, actor, data):
        async for root, ref, row in _questions(session, actor):
            if ref != request_id:
                continue
            for choice in answers.answers:
                values = [
                    *choice.selected,
                    *([choice.custom] if choice.custom is not None else []),
                ]
                if not values or any(not _quoted(actor.prompt, v) for v in values):
                    raise PlatformToolError(
                        "ANSWER_NOT_EXPLICIT",
                        "请只转交本轮用户原话。无法确定时请用户直接在提问卡回答。",
                    )
            try:
                await submit_action(
                    session,
                    service,
                    actor.owner_id,
                    row.task_id,
                    row.pause_id,
                    row.call_id,
                    answers,
                    relayed_by=actor.id,
                )
            except HTTPException as exc:
                raise PlatformToolError(
                    "QUESTION_CHANGED", "回答未提交，请刷新待办或使用提问卡。"
                ) from exc
            title = await session.scalar(
                select(TaskInput.request_body["background_title"].as_string()).where(
                    TaskInput.task_id == root
                )
            )
            return {
                "status": "accepted",
                "request_id": ref,
                "task_id": root,
                "title": title,
            }
        raise PlatformToolError(
            "QUESTION_UNAVAILABLE", "该问题不在当前对话的待答列表中，本次没有提交。"
        )

    async with service.db.sessions.begin() as session:
        actor = await _coordinator(session, token)
        return await apply_local(
            session,
            actor,
            key,
            "answer_background_question",
            {"request_id": request_id, "answers": answers.model_dump(mode="json")},
            submit,
        )


async def supplement(
    service, token: Claim, key: str, task_id: str, message: str
) -> dict:
    async def write(session, actor, data):
        if not _quoted(actor.prompt, message):
            raise PlatformToolError(
                "NOT_QUOTED", "只允许发送本轮用户明确提供的补充原文。"
            )
        # Never take a lock on another coordinator, even with a forged ID.
        allowed = await session.scalar(
            select(Task.id).where(
                Task.id == task_id,
                Task.owner_id == actor.owner_id,
                Task.conversation_id == actor.conversation_id,
                Task.background_for.is_not(None),
            )
        )
        if not allowed:
            raise PlatformToolError("UNKNOWN_WORK", "找不到本对话的后台工作。")
        job = await locked_task(session, task_id, actor.owner_id)
        if job.workflow_version_id:
            raise PlatformToolError(
                "FIXED_INPUT", "工作流输入已固定。修改参数须经用户确认后另行发起。"
            )
        if (
            job.outcome
            or job.stop_requested_at
            or (
                job.pause_id
                and await session.scalar(
                    select(PendingAction.call_id).where(
                        PendingAction.task_id == job.id,
                        PendingAction.pause_id == job.pause_id,
                        PendingAction.kind == "join",
                    )
                )
            )
        ):
            raise PlatformToolError("WORK_ENDED", "任务已收尾或停止，未发送补充。")
        prior = job.supplements or []
        if (
            len(prior) >= 16
            or sum(len(item["text"]) for item in prior) + len(message) > 8000
        ):
            raise PlatformToolError(
                "UPDATE_LIMIT", "已达到本项工作的补充上限，补充未记录。"
            )
        job.supplements = [
            *prior,
            {"source": actor.id, "text": message, "included": False},
        ]
        return {
            "task_id": job.id,
            "status": "recorded",
            "title": job.inputs.request_body.get("background_title"),
            "awaiting_input": bool(job.pause_id),
            "notice": "已记录，下次模型调用时读取。未代答待办或中断操作。",
        }

    async with service.db.sessions.begin() as session:
        actor = await _coordinator(session, token)
        return await apply_local(
            session,
            actor,
            key,
            "send_background_message",
            {"task_id": task_id, "message": message},
            write,
        )
