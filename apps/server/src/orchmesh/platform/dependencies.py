"""Process-local dependencies and identities shared by authorized tool functions."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Never

from pydantic_ai import RunContext
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Operation, Task
from .operations import check_receipt, identity, local_receipt

if TYPE_CHECKING:
    from .tasks import Tasks
    from .turn import Turn


@dataclass(frozen=True)
class RunDeps:
    """Rebind this worker to the recorded input on every run and replay."""

    app: Tasks
    turn: Turn

    def __getstate__(self) -> Never:
        raise TypeError("Process dependencies must not enter a durable snapshot")


def operation_key(ctx: RunContext[RunDeps]) -> str:
    if not ctx.tool_call_id:
        raise ValueError("Missing tool call ID")
    return identity(ctx.deps.turn.token.turn_id, ctx.run_step, ctx.tool_call_id)


async def local_write(
    session: AsyncSession,
    task: Task,
    ctx: RunContext[RunDeps],
    args: dict,
    write: Callable[[AsyncSession, Task, dict, str], Awaitable[dict]],
) -> dict:
    """The caller authorizes and locks the task in this same transaction."""
    name = ctx.tool_name
    if not name:
        raise ValueError("Missing tool name")
    key = operation_key(ctx)
    if existing := await session.get(Operation, (task.id, key)):
        receipt = check_receipt(existing, name, args)
        if not receipt:
            raise ValueError("Missing receipt")
        return receipt["result"]
    result = await write(session, task, args, key)
    session.add(local_receipt(task, key, name, args, result))
    return result
