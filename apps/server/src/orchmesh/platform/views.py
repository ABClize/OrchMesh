"""Owner-scoped projections of task actions and operation notices."""

from collections import defaultdict
from collections.abc import Collection

from sqlalchemy import and_, or_, select

from ..storage import (
    Artifact,
    Operation,
    PendingAction,
    SandboxBinding,
    Task,
    TaskInput,
    now_utc,
    utc,
)
from .interactions import (
    ApprovalCard,
    HumanAction,
    OperationNotice,
    QuestionCard,
    ReviewCard,
    WorkflowReviewCard,
)


def task_activity(
    manager, task: Task, reasons: Collection[str], waiting_on_task: bool
) -> str:
    """Local activity explains the current phase without changing task status."""
    if task.status == "waiting":
        for reason, activity in (
            ("review", "waiting_review"),
            ("approval", "waiting_approval"),
            ("question", "waiting_user"),
        ):
            if reason in reasons:
                return activity
        return "waiting_dependency" if waiting_on_task else "resuming_or_transitioning"
    if task.status == "running":
        if task.id in manager.sandboxes.waiting:
            return "waiting_sandbox"
        if task.id in manager.active_runs:
            return "executing"
        if task.id in manager.live:
            return "saving" if manager.live[task.id] else "awaiting_capacity"
        return "resuming_or_transitioning"
    return task.status


async def open_actions(session, tasks: list[Task]) -> dict[str, list[PendingAction]]:
    active = {t.id: t.pause_id for t in tasks if t.status == "waiting"}
    actions = defaultdict(list)
    if active:
        rows = await session.scalars(
            select(PendingAction)
            .where(
                PendingAction.task_id.in_(active.keys()),
                PendingAction.resolved_at.is_(None),
            )
            .order_by(PendingAction.call_id)
        )
        for row in rows:
            if active[row.task_id] == row.pause_id:
                actions[row.task_id].append(row)
    return actions


def human_actions(actions: list[PendingAction]) -> list[HumanAction]:
    cards: list[HumanAction] = []
    now = now_utc()
    for action in actions:
        data = action.payload
        ids = dict(call_id=action.call_id, pause_id=action.pause_id)
        if action.kind == "review":
            cards.append(
                ReviewCard(
                    **ids,
                    kind="review",
                    tool=data["tool"],
                    operation_id=data["operation_id"],
                )
            )
        elif action.deadline and utc(action.deadline) > now:
            deadline = utc(action.deadline).timestamp() * 1000
            if action.kind == "approval" and data.get("workflow_review") is True:
                cards.append(
                    WorkflowReviewCard(
                        **ids,
                        kind="workflow_review",
                        deadline=deadline,
                        title=data["title"],
                        instruction=data["instruction"],
                        report=data["report"],
                        context=data["context"],
                    )
                )
            elif action.kind == "approval":
                cards.append(
                    ApprovalCard(
                        **ids,
                        kind="approval",
                        deadline=deadline,
                        tool=data["tool"],
                        connection=data["connection"],
                        host=data["host"],
                        arguments=data["arguments"],
                    )
                )
            elif action.kind == "question":
                cards.append(
                    QuestionCard.model_validate(
                        {
                            **ids,
                            "kind": "question",
                            "shared": data.get("shared", False),
                            "deadline": deadline,
                            "questions": [
                                {"multi_select": False, **q, "id": q["header"]}
                                for q in data["questions"]
                            ],
                        }
                    )
                )
    return cards


async def operation_notices(
    session, owner, conversation_id, task_id=None
) -> list[OperationNotice]:
    """Distinguish unresolved calls from approved operations on stopped tasks."""
    linked = select(PendingAction.call_id).where(
        PendingAction.task_id == Task.id,
        PendingAction.payload["operation_id"].as_string() == Operation.operation_id,
    )
    review = linked.where(PendingAction.kind == "review").exists()
    approved = linked.where(
        PendingAction.kind == "approval",
        PendingAction.resolution["answer"]["approved"].as_boolean().is_(True),
    ).exists()
    # Never project the receipt body. Arrival is not proof of business success.
    query = (
        select(
            Operation.task_id,
            Operation.operation_id,
            Operation.tool,
            Operation.registered_at,
            Operation.acknowledged_at,
            Operation.receipt.is_not(None).label("receipt_recorded"),
            TaskInput.execution_spec["agent_name"].as_string().label("name"),
        )
        .join(Task, Task.id == Operation.task_id)
        .join(TaskInput, TaskInput.task_id == Task.id)
        .where(
            Task.owner_id == owner,
            Task.conversation_id == conversation_id,
            or_(
                and_(
                    Operation.receipt.is_(None),
                    or_(
                        Task.outcome.is_not(None),
                        Task.stop_requested_at.is_not(None),
                        Operation.acknowledged_at.is_not(None),
                        review,
                    ),
                ),
                and_(
                    Task.outcome == "cancelled",
                    Operation.receipt.is_not(None),
                    approved,
                ),
            ),
        )
        .order_by(Operation.registered_at, Operation.operation_id)
    )
    if task_id:
        query = query.where(Task.id == task_id)
    return [
        OperationNotice(
            task_id=op.task_id,
            name=op.name,
            operation_id=op.operation_id,
            receipt_recorded=op.receipt_recorded,
            tool=op.tool,
            registered_at=utc(op.registered_at).timestamp() * 1000,
            acknowledged=op.acknowledged_at is not None,
        )
        for op in await session.execute(query)
    ]


def file_summary(item: Artifact) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "size": item.size,
        "path": f"@artifacts/{item.id}/{item.name}",
    }


async def task_listing(db, conversation_id, owner_id):
    async with db.sessions() as session:
        tasks = list(
            await session.scalars(
                select(Task)
                .where(
                    Task.conversation_id == conversation_id, Task.owner_id == owner_id
                )
                .order_by(Task.created_at, Task.id)
            )
        )
        artifacts = await session.scalars(
            select(Artifact).where(
                Artifact.conversation_id == conversation_id,
                Artifact.owner_id == owner_id,
                Artifact.task_id != "input",
            )
        )
        files = defaultdict(list)
        for item in artifacts:
            files[item.task_id].append(file_summary(item))
        actions = await open_actions(session, tasks)
        notices: dict[str, list[OperationNotice]] = defaultdict(list)
        if any(task.trial for task in tasks):
            for notice in await operation_notices(session, owner_id, conversation_id):
                notices[notice.task_id].append(notice)
        boxes = (
            set(
                await session.scalars(
                    select(SandboxBinding.task_id).where(
                        SandboxBinding.task_id.in_([t.id for t in tasks])
                    )
                )
            )
            if tasks
            else set()
        )
        return [
            {
                "id": t.id,
                "kind": t.kind,
                "root_id": t.root_id,
                "parent_id": t.parent_id,
                "background_for": t.background_for,
                "reported_by": t.reported_by,
                "agent_id": t.agent_id,
                "workflow_id": t.workflow_id,
                "version_id": t.workflow_version_id or t.version_id,
                "prompt": t.prompt,
                "name": t.definition.get("name", "Agent"),
                "status": t.status,
                "revision": t.revision,
                "actions": human_actions(actions[t.id]),
                **({"notices": notices[t.id]} if t.id in notices else {}),
                "waiting_for": sorted(
                    {d for a in actions[t.id] for d in (a.depends_on or [])}
                ),
                "reasons": sorted({a.kind for a in actions[t.id]}),
                "sandbox": t.id in boxes,
                "artifacts": files[t.id],
                "error": t.error,
                "result": (t.resolution or {}).get("summary"),
            }
            for t in tasks
        ]
