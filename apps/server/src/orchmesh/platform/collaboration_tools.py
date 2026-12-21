"""Delegation, observation and collection are distinct authorizations."""

from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field
from pydantic_ai import CallDeferred, RunContext
from pydantic_ai.toolsets import FunctionToolset

from .catalog import Keywords, PageOffset, PageSize, published_agent_catalog
from .coordination import authorized, delegate, task_result, task_statuses
from .dependencies import RunDeps, operation_key
from .tool_errors import PlatformToolError


def register(group: FunctionToolset[RunDeps]) -> None:
    group.add_function(discover_agents)
    group.add_function(start_agent_task)
    group.add_function(wait_for_tasks)
    group.add_function(list_agent_tasks)
    group.add_function(get_task_result)


async def discover_agents(
    ctx: RunContext[RunDeps],
    query: Keywords = "",
    limit: PageSize = 5,
    offset: PageOffset = 0,
) -> dict:
    """Find published agents by ID, name or keywords for start_agent_task.

    Browse with an empty query. Pass next_offset to continue.
    Use list_agent_tasks for existing assignments.
    """
    async with ctx.deps.app.db.sessions.begin() as session:
        await authorized(session, ctx.deps.turn.token, collaboration=True)
        return await published_agent_catalog(session, query, limit, offset)


async def start_agent_task(
    ctx: RunContext[RunDeps],
    agent_id: Annotated[str, Field(min_length=1)],
    task: Annotated[str, Field(min_length=1, max_length=32000)],
    work_key: Annotated[str, Field(min_length=1, max_length=70)],
    input_ids: list[str] | None = None,
    version_id: str | None = None,
    retry_of: str | None = None,
) -> dict:
    """Start or reuse a published agent task and immediately return its task_id.

    Start independent assignments before waiting. Use wait_for_tasks for
    status and get_task_result for output.

    Args:
        agent_id: Exact published id from discover_agents.
        task: Assignment, necessary context and expected deliverable.
        work_key: Stable key to reuse only for the same agent and assignment.
        input_ids: File IDs explicitly granted to this task.
        version_id: Optional published version from discover_agents.
        retry_of: Failed task ID to redo with a new work key.
    """
    try:
        return await delegate(
            ctx.deps.app,
            ctx.deps.turn.token,
            operation_key(ctx),
            agent_id,
            task,
            work_key,
            input_ids=input_ids,
            version_id=version_id,
            retry_of=retry_of,
        )
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        raise PlatformToolError(
            "AGENT_UNAVAILABLE",
            "智能体或文件不可用，请用 discover_agents 核对已发布版本和文件授权。",
        ) from None


async def wait_for_tasks(
    ctx: RunContext[RunDeps],
    task_ids: Annotated[list[str], Field(min_length=1, max_length=128)],
    mode: Literal["all", "any"] = "all",
) -> None:
    """Wait for all or any listed tasks and return statuses only, including failures.

    Copy task_ids from start_agent_task or list_agent_tasks. Never wait on
    yourself or an ancestor. Collect output separately with get_task_result.
    """
    async with ctx.deps.app.db.sessions.begin() as session:
        await authorized(session, ctx.deps.turn.token, collaboration=True)
    raise CallDeferred(metadata={"wait": {"task_ids": task_ids, "mode": mode}})


async def list_agent_tasks(ctx: RunContext[RunDeps]) -> dict:
    """List task IDs and statuses in this collaboration for wait_for_tasks."""
    return {"tasks": await task_statuses(ctx.deps.app, ctx.deps.turn.token)}


async def get_task_result(ctx: RunContext[RunDeps], task_id: str) -> dict:
    """Collect your own delegated or reused task's final result and files.

    Active tasks return status only. Read delivered files at input_path
    or pass their IDs in input_ids.
    """
    try:
        return await task_result(ctx.deps.app, ctx.deps.turn.token, task_id)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        raise PlatformToolError(
            "TASK_UNAVAILABLE",
            "请用 list_agent_tasks 核对编号。仅可领取自己委派或已复用任务的结果。",
        ) from None
