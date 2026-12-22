"""Scope personal preferences to the account and the directly addressed assistant."""

from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Conversation, Memory, Preference, Task, User

MAX_ENTRY_CHARS = 1024
MAX_SELECTED_CHARS = 2048
MAX_ENTRIES = 20


def normalize(content: str) -> str:
    value = content.strip()
    if not value or "\0" in value or len(content) > MAX_ENTRY_CHARS:
        raise ValueError(f"记忆内容不能为空，每条最多 {MAX_ENTRY_CHARS} 个字符。")
    return value


async def lock_owner(session: AsyncSession, owner: UUID) -> None:
    """Serialize account edits and tool writes even before any preference exists."""
    current = await session.scalar(
        select(User.id)
        .where(User.id == owner, User.is_active.is_(True))
        .with_for_update()
    )
    if current is None:
        raise HTTPException(403, "Account unavailable")


async def matching(
    session: AsyncSession, owner: UUID, agent_id: str | None, content: str
) -> Memory | None:
    """Look up an entry under the owner's write lock, including disabled entries."""
    # Older editors preserved surrounding whitespace. SQL trim drops only
    # spaces, so compare candidates using the same Unicode rules as new writes.
    rows = await session.stream_scalars(
        select(Memory)
        .where(
            Memory.owner_id == owner,
            Memory.agent_id == agent_id,
            Memory.content.contains(content, autoescape=True),
        )
        .order_by(Memory.enabled.desc(), Memory.created_at.desc(), Memory.id)
        .execution_options(yield_per=MAX_ENTRIES)
    )
    try:
        async for row in rows:
            if row.content.strip() == content:
                return row
    finally:
        await rows.close()
    return None


async def enabled(session: AsyncSession, task: Task) -> bool:
    """Check the current switch and both the admitted task and its conversation."""
    if (
        task.parent_id is not None
        or task.legacy
        or task.trial
        or (not task.agent_id and task.version_id != "assistant-v1")
        or task.definition.get("skill_trial") is not None
    ):
        return False
    row = (
        await session.execute(
            select(
                Conversation.agent_id,
                Conversation.skill_trial,
                Preference.memory_enabled,
            )
            .outerjoin(Preference, Preference.owner_id == Conversation.user_id)
            .where(
                Conversation.id == task.conversation_id,
                Conversation.user_id == task.owner_id,
                Conversation.legacy.is_(False),
                Conversation.trial_revision.is_(None),
                Conversation.memory_enabled.is_(True),
            )
        )
    ).one_or_none()
    return bool(
        row
        and row.memory_enabled is not False
        and row.skill_trial is None
        and row.agent_id == task.agent_id
    )


async def selected(session: AsyncSession, task: Task) -> list[str]:
    """Prioritize this assistant's latest entries, then fill with global ones."""
    if not await enabled(session, task):
        return []
    stmt = (
        select(Memory.content)
        .where(
            Memory.owner_id == task.owner_id,
            Memory.enabled.is_(True),
            or_(Memory.agent_id == task.agent_id, Memory.agent_id.is_(None)),
            func.length(Memory.content).between(1, MAX_ENTRY_CHARS),
        )
        .order_by(Memory.agent_id.is_(None), Memory.created_at.desc(), Memory.id)
        .execution_options(yield_per=MAX_ENTRIES)
    )
    # Legacy duplicates and entries too long for the remaining budget should
    # not crowd out older preferences. Stop reading as soon as the budget fills.
    values: list[str] = []
    remaining = MAX_SELECTED_CHARS
    rows = await session.stream_scalars(stmt)
    try:
        async for raw in rows:
            content = raw.strip()
            if not content or len(content) > remaining or content in values:
                continue
            values.append(content)
            remaining -= len(content)
            if not remaining or len(values) == MAX_ENTRIES:
                break
    finally:
        await rows.close()
    return values
