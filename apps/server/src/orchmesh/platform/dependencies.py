"""Process-local dependencies and identities shared by authorized tool functions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Never

from pydantic_ai import RunContext

from .operations import identity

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
