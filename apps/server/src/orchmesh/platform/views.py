"""Owner-scoped projections. Fetch only active, unresolved items."""

from collections import defaultdict

from sqlalchemy import select

from ..storage import Artifact, PendingAction, SandboxBinding, Task, now_utc, utc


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


def questions(actions: list[PendingAction]) -> list[dict]:
    reviews = [
        {
            "callId": a.call_id,
            "pauseId": a.pause_id,
            "review": True,
            "tool": a.payload["tool"],
            "questions": [],
        }
        for a in actions
        if a.kind == "review"
    ]
    return reviews + [
        {
            "callId": action.call_id,
            "pauseId": action.pause_id,
            "questions": [
                {**q, "id": q["header"]} for q in action.payload["questions"]
            ],
            "deadline": utc(action.deadline).timestamp() * 1000
            if action.deadline
            else None,
        }
        for action in actions
        if action.kind == "question"
        and (action.deadline is None or utc(action.deadline) > now_utc())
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
                "root_id": t.root_id,
                "parent_id": t.parent_id,
                "agent_id": t.agent_id,
                "version_id": t.version_id,
                "prompt": t.prompt,
                "name": t.definition.get("name", "Agent"),
                "status": t.status,
                "revision": t.revision,
                "questions": questions(actions[t.id]),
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
