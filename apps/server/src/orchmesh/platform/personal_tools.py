"""Personal context tools. Recheck the user's preferences at write time."""

from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Memory, Task
from . import knowledge, preferences
from .coordination import authorized
from .dependencies import RunDeps, operation_key
from .operations import apply_local
from .tool_errors import PlatformToolError


async def search_knowledge(
    ctx: RunContext[RunDeps],
    query: Annotated[str, Field(min_length=1, max_length=1000)],
) -> dict:
    """Search the agent's authorized knowledge or your personal knowledge.

    Cite source titles. Distinguish no_authorized_knowledge from no_match.
    """
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        return await knowledge.search(session, task, query)


async def remember_preference(
    ctx: RunContext[RunDeps],
    content: Annotated[
        str, Field(min_length=1, max_length=preferences.MAX_ENTRY_CHARS)
    ],
) -> dict:
    """Save a stable user preference for this agent or globally in OrchMesh.

    Only store explicitly expressed preferences. Never store task results or secrets.
    """
    try:
        content = preferences.normalize(content)
    except ValueError as error:
        raise PlatformToolError("INVALID_MEMORY", str(error)) from None
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        await preferences.lock_owner(session, task.owner_id)
        if not await preferences.enabled(session, task):
            raise PlatformToolError(
                "MEMORY_DISABLED",
                "Memory is unavailable for this task. Continue without saving.",
            )
        return await apply_local(
            session,
            task,
            operation_key(ctx),
            "remember_preference",
            {"content": content},
            _save,
        )


async def _save(session: AsyncSession, task: Task, args: dict) -> dict:
    entry = await preferences.matching(
        session, task.owner_id, task.agent_id, args["content"]
    )
    if entry is None:
        entry = Memory(
            owner_id=task.owner_id,
            agent_id=task.agent_id,
            content=args["content"],
        )
        session.add(entry)
        await session.flush()
    elif not entry.enabled:
        raise PlatformToolError(
            "MEMORY_DISABLED",
            "This preference is disabled. Only the user can enable it.",
        )
    return {
        "memory_id": entry.id,
        "status": "saved",
        "scope": "agent" if task.agent_id else "personal",
    }
