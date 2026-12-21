"""Personal context tools. Recheck the user's preferences at write time."""

import uuid
from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext

from ..storage import Memory, Preference
from . import knowledge
from .coordination import authorized
from .dependencies import RunDeps, local_write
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
    content: Annotated[str, Field(min_length=1, max_length=32000)],
) -> dict:
    """Save a stable user preference for this agent or globally in OrchMesh.

    Only store explicitly expressed preferences. Never store task results or secrets.
    """
    content = content.strip()
    if not content:
        raise PlatformToolError("INVALID_MEMORY", "content must be non-empty.")
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        preference = await session.get(Preference, task.owner_id)
        if preference and not preference.memory_enabled:
            raise PlatformToolError(
                "MEMORY_DISABLED",
                "Memory is disabled by the user; continue without saving.",
            )
        return await local_write(session, task, ctx, {"content": content}, _save)


async def _save(session, task, args, key):
    identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
    session.add(
        Memory(
            id=identifier,
            owner_id=task.owner_id,
            agent_id=task.agent_id,
            content=args["content"],
        )
    )
    return {
        "memory_id": identifier,
        "status": "saved",
        "scope": "agent" if task.agent_id else "personal",
    }
