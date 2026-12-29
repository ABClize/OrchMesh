"""Stable side-effect identities and receipts. Do not infer success from a retry."""

import hashlib
import json
from collections.abc import Awaitable, Callable

from pydantic_ai import CallDeferred
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Operation, Task, TaskInput
from .mcp_grants import bound_connection, connections, public_name
from .tool_errors import PlatformToolError
from .workfiles import workspace_path

UNKNOWN_RECEIPT = "orchmesh.unknown.v1"


class OperationConflict(PlatformToolError):
    def __init__(self):
        super().__init__("OPERATION_CONFLICT", "Operation identity conflict")
        self.args = ()  # Replay calls this no-argument constructor.


def pending_result() -> dict:
    return {
        "error": "PENDING_OPERATION",
        "message": "存在未核实操作，当前请求未执行。",
    }


def unknown_result() -> dict:
    """The response to the original call stays fixed after acknowledgment."""
    return {
        "kind": UNKNOWN_RECEIPT,
        "unknown": True,
        "message": "操作结果无法核实。用户已知悉，不得重发。",
    }


async def outstanding(session: AsyncSession, tid: str):
    """Only an unresolved review occupies the single dispatch slot."""
    return await session.scalar(
        select(Operation.tool).where(
            Operation.task_id == tid,
            Operation.receipt.is_(None),
            Operation.acknowledged_at.is_(None),
        )
    )


def identity(*parts) -> str:
    return hashlib.sha256(
        json.dumps(
            parts,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def effect_ref(tool: str, args: dict) -> str:
    """Match local writes by effect, independent of timeouts and path spelling.

    Remote schemas are opaque. A similarly named MCP parameter may change
    the requested operation, so it stays part of that tool's identity.
    """
    if tool == "run_command":
        args = {"command": args["command"]}
    elif tool in {"write", "edit"}:
        args = {**args, "path": workspace_path(args["path"])}
        args.pop("expected_hash", None)
    return identity(args)


def _operation(task: Task, key: str, name: str, args: dict) -> Operation:
    return Operation(
        task_id=task.id,
        operation_id=key,
        tool=name,
        request_ref=identity(args),
        effect_ref=effect_ref(name, args),
        writer_epoch=task.writer_epoch,
    )


def local_receipt(
    task: Task, key: str, name: str, args: dict, result: dict
) -> Operation:
    operation = _operation(task, key, name, args)
    operation.receipt = {"result": result}
    return operation


async def apply_local(
    session: AsyncSession,
    task: Task,
    key: str,
    name: str,
    args: dict,
    write: Callable[[AsyncSession, Task, dict], Awaitable[dict]],
) -> dict:
    """Run only inside the caller's authorization and task-lock transaction."""
    if saved := await before_write(session, task.id, key, name, args):
        return saved["result"]
    op = _operation(task, key, name, args)
    result = await write(session, task, args)
    op.receipt = {"result": result}
    session.add(op)
    return result


def check_receipt(existing: Operation, tool: str, args: dict) -> dict | None:
    """Return the tool's replay value, even when newer evidence exists."""
    if existing.tool != tool or existing.request_ref != identity(args):
        raise OperationConflict()
    if existing.acknowledged_at is not None:
        return {"result": unknown_result()}
    return existing.receipt


def _incomplete_result():
    return (
        Operation.receipt["result"]["error"]
        .as_string()
        .in_(("MCP_RESULT_SIZE", "MCP_RESULT_ENCODING", "MCP_RESULT_REVOKED"))
    )


async def require_mcp_access(session: AsyncSession, task: Task) -> None:
    """A resumed turn can contain earlier results even without a new tool call."""
    grants = task.inputs.execution_spec.get("mcps", [])
    if not grants:
        return
    live = await connections(session, task, lock=True)
    if len(live) == len(grants):
        return
    if not task.agent_id and not task.workflow_version_id:
        # Default-assistant connections are optional until they contribute data.
        tools = await session.scalars(
            select(Operation.tool)
            .distinct()
            .where(
                Operation.task_id == task.id,
                Operation.tool.startswith("mcp__", autoescape=True),
                Operation.receipt.is_not(None),
                Operation.acknowledged_at.is_(None),
                _incomplete_result().is_not(True),
            )
        )
        if all(bound_connection(name, grants, live) for name in tools):
            return
    raise PlatformToolError("MCP_REVOKED", "此任务使用的 MCP 授权已失效，请重新提交。")


def unconfirmed_tasks(actor: Task):
    """Delegation and retry targets are scoped to the current tree."""
    return (
        select(Operation.task_id)
        .join(Task, Operation.task_id == Task.id)
        .where(
            Task.owner_id == actor.owner_id,
            Task.root_id == actor.root_id,
            Task.conversation_id == actor.conversation_id,
            Operation.receipt.is_(None),
        )
    )


async def remote_conflict(session, actor, remote, name, args, *, reserve=False):
    """A new Task or a renamed connection cannot clear an unknown write."""
    (server_id,) = (
        m["id"]
        for m in actor.inputs.execution_spec["mcps"]
        if public_name(m["name"], remote) == name
    )
    effect = effect_ref(name, args)
    if reserve and session.get_bind().dialect.name == "postgresql":
        # Independent roots do not share a task lock. Serialize the final
        # read and reservation, never the network call. READ COMMITTED gives
        # the following SELECT a fresh snapshot after a competing commit.
        key = identity(
            "orchmesh.mcp",
            str(actor.owner_id),
            actor.conversation_id,
            server_id,
            remote,
            effect,
        )
        await session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(key, 0)))
        )
    matches = await session.execute(
        select(Operation.tool, TaskInput.execution_spec["mcps"])
        .select_from(Operation)
        .join(Task, Operation.task_id == Task.id)
        .join(TaskInput, TaskInput.task_id == Task.id)
        .where(
            Task.owner_id == actor.owner_id,
            Task.conversation_id == actor.conversation_id,
            Task.id != actor.id,
            Operation.effect_ref == effect,
            or_(
                Operation.receipt.is_(None),
                Operation.acknowledged_at.is_not(None),
                (Task.root_id == actor.root_id) & _incomplete_result(),
            ),
        )
    )
    return any(
        grant["id"] == server_id and public_name(grant["name"], remote) == tool
        for tool, grants in matches
        for grant in grants or []
    )


async def before_write(session, task_id: str, key: str, name: str, args: dict):
    """Reuse a receipt or block conflicting writes before dispatch."""
    if existing := await session.get(Operation, (task_id, key)):
        saved = check_receipt(existing, name, args)
        if saved is None:
            raise CallDeferred(metadata={"operation_id": key})
        return saved
    if await outstanding(session, task_id):
        return {"result": pending_result()}
    # A fresh call ID is not permission to resend after review or truncation.
    previous = await session.scalar(
        select(Operation)
        .where(
            Operation.task_id == task_id,
            Operation.tool == name,
            Operation.effect_ref == effect_ref(name, args),
            or_(Operation.acknowledged_at.is_not(None), _incomplete_result()),
        )
        .limit(1)
    )
    if previous is None:
        return None
    # Similarity can veto a dispatch, never authorize another operation's receipt.
    if previous.acknowledged_at:
        return {
            "result": {
                "error": "UNCONFIRMED_OPERATION",
                "operation_id": previous.operation_id,
                "message": "本次未执行。请核对先前已知悉的操作，不得重发。",
            }
        }
    return {
        "result": {
            "error": "DUPLICATE_OPERATION",
            "operation_id": previous.operation_id,
            "message": "原操作已收到回执，正文不完整。本次未执行，不得重发。",
        }
    }


async def begin_effect(
    session,
    task: Task,
    key: str,
    name: str,
    args: dict,
    *,
    remote: str | None = None,
    lookup_tool: str | None = None,
):
    """Return a recorded result, or reserve the only outstanding write for dispatch."""
    if saved := await before_write(session, task.id, key, name, args):
        return saved
    if remote is not None and await remote_conflict(
        session, task, remote, name, args, reserve=True
    ):
        return {
            "result": {
                "error": "UNCONFIRMED_OPERATION",
                "message": "相同操作尚无完整回执。本次未执行，请核实，不得重发。",
            }
        }
    operation = _operation(task, key, name, args)
    operation.lookup_tool = lookup_tool
    session.add(operation)
    return None


async def record_evidence(
    service,
    token,
    key: str,
    name: str,
    args: dict,
    result,
    *,
    mcp_wrapped: bool = False,
    verify: Callable[[AsyncSession, Task], Awaitable[dict]] | None = None,
    via_lookup: bool = False,
    apply_write: Callable[[AsyncSession, Task], Awaitable[None]] | None = None,
):
    """A late receipt may close its review. It cannot resurrect a revoked writer."""

    from ..storage import PendingAction
    from .coordination import authorized, locked_task
    from .pauses import clock, resolve

    async with service.db.sessions.begin() as session:
        task = (
            await authorized(session, token)
            if via_lookup
            else await locked_task(session, token.task_id, token.owner)
        )
        op = await session.get(Operation, (task.id, key))
        if not op or op.writer_epoch != token.epoch:
            raise ValueError("Operation ownership mismatch")
        saved = check_receipt(op, name, args)
        if verify:
            try:
                await verify(session, task)
            except PlatformToolError:
                # A direct response can outlive its grant. Retain only the
                # fact of arrival, never the payload or an older cached value.
                result = {
                    "error": "MCP_RESULT_REVOKED",
                    "operation_id": key,
                    "message": "已收到答复，授权已失效，无法提供正文。不得重发。",
                }
                if op.receipt is not None:
                    return result
                mcp_wrapped = False
        if op.receipt is not None:
            assert saved is not None
            return saved["result"]
        # Only a new, unacknowledged result may advance state with its receipt.
        if apply_write and saved is None and not task.stop_requested_at:
            await apply_write(session, task)
        op.receipt = {
            "result": result,
            **({"via_lookup": True} if via_lookup else {}),
            **({"mcp_wrapped": True} if mcp_wrapped else {}),
        }
        if (
            name.startswith("mcp__")
            and task.inputs.request_body.get("delivery") == "structured"
        ):
            # JSONB can expand 1e20 to an integer. Do not certify a changed type.
            op.receipt["result_digest"] = identity(result)
        if saved is not None:
            # The user already closed this review. Only the evidence can change.
            return saved["result"]
        if task.status == "waiting" and task.pause_id:
            pending = await session.scalars(
                select(PendingAction).where(
                    PendingAction.task_id == task.id,
                    PendingAction.pause_id == task.pause_id,
                    PendingAction.kind == "review",
                    PendingAction.resolved_at.is_(None),
                )
            )
            for row in pending:
                if row.payload.get("operation_id") == key:
                    resolve(row, await clock(session), result=result)
                    task.revision += 1
                    await service.wake(
                        session, [(task.id, task.pause_id)], f"receipt/{key}"
                    )
    return result
