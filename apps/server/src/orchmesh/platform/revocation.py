"""Emergency revocation fences a live tree in the grant owner's transaction."""

from collections.abc import Callable
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..storage import Task
from .artifacts import borrowed_sources
from .dispatch import Dispatch
from .lifecycle import stop_tree


async def stop_affected(
    session: AsyncSession,
    service: Dispatch,
    matches: Callable[[Task], bool],
    *,
    owner: UUID | None,
) -> int:
    """Caller holds the resource lock used by admission and publication.

    A finished collaborator's result may be in another member's workspace.
    Delegations cannot cross a root, so fence the entire active root once.
    Never follow a content hash into unrelated conversations.
    """
    root = aliased(Task)
    query = (
        select(Task)
        .join(
            root,
            (Task.root_id == root.id)
            & (Task.owner_id == root.owner_id)
            & (Task.conversation_id == root.conversation_id),
        )
        .where(
            root.parent_id.is_(None),
            root.outcome.is_(None),
            root.stop_requested_at.is_(None),
        )
    )
    if owner is not None:
        query = query.where(root.owner_id == owner)
    targets: set[str] = set()
    borrowers: dict[str, set[tuple[UUID, str]]] = {}
    for task in await session.scalars(query):
        if matches(task):
            targets.add(task.root_id)
        elif not task.parent_id:
            # A later turn or a fork can mount a loan from a settled tree.
            for grant in task.inputs.execution_spec.get("grants", []):
                borrowers.setdefault(grant["id"], set()).add((task.owner_id, task.id))
    if borrowers:
        for file_id, source in await session.execute(
            borrowed_sources(borrowers.keys())
        ):
            if matches(source):
                targets.update(
                    tid for uid, tid in borrowers[file_id] if uid == source.owner_id
                )
    if not targets:
        return 0
    # A normal turn takes its root lock before rechecking resources. Never
    # wait on that lock while holding the grant in the opposite order.
    try:
        roots = list(
            await session.scalars(
                select(Task)
                .where(
                    Task.id.in_(targets),
                    Task.parent_id.is_(None),
                    Task.outcome.is_(None),
                    Task.stop_requested_at.is_(None),
                )
                .order_by(Task.id)
                .with_for_update(nowait=True)
                .execution_options(populate_existing=True)
            )
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != "55P03":
            raise
        raise HTTPException(409, "任务正在更新，紧急撤权未生效，请重试。") from None
    for task in roots:
        await stop_tree(session, service, task)
    return len(roots)
