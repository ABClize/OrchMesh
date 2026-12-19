"""Stable side-effect identities and receipts. Do not infer success from a retry."""

import hashlib
import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Operation, Task, TaskInput
from .workfiles import workspace_path


async def outstanding(session: AsyncSession, tid: str):
    return await session.scalar(
        select(Operation.tool).where(
            Operation.task_id == tid, Operation.receipt.is_(None)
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


def check_receipt(existing: Operation, tool: str, args: dict) -> dict | None:
    if existing.tool != tool or existing.input_ref != effect_ref(tool, args):
        raise ValueError("Operation identity conflict")
    return existing.receipt


def local_receipt(
    task: Task, key: str, name: str, args: dict, result: dict
) -> Operation:
    return Operation(
        task_id=task.id,
        operation_id=key,
        tool=name,
        input_ref=effect_ref(name, args),
        writer_epoch=task.writer_epoch,
        receipt={"result": result},
    )


def unconfirmed_tasks(actor: Task):
    """Find missing receipts, including those acknowledged as permanently unknown."""
    return (
        select(Operation.task_id)
        .join(Task, Operation.task_id == Task.id)
        .where(
            Task.owner_id == actor.owner_id,
            Task.root_id == actor.root_id,
            Task.conversation_id == actor.conversation_id,
            or_(
                Operation.receipt.is_(None),
                Operation.receipt["acknowledged"].as_boolean().is_(True),
            ),
        )
    )


async def remote_conflict(session, actor, connection, name, args):
    """Compare grants by connection identity, never by a user-chosen display name."""
    server_id = next(
        m["id"] for m in actor.inputs.execution_spec["mcps"] if m["name"] == connection
    )
    matches = unconfirmed_tasks(actor).where(
        Operation.task_id != actor.id,
        Operation.tool == name,
        Operation.input_ref == effect_ref(name, args),
    )
    bindings = await session.scalars(
        select(TaskInput.execution_spec["mcps"]).where(TaskInput.task_id.in_(matches))
    )
    return any(
        m["id"] == server_id and m["name"] == connection
        for group in bindings
        for m in group or []
    )


async def acknowledged(session, task_id: str, name: str, args: dict):
    """A fresh model call ID cannot bypass an acknowledged unknown outcome."""

    receipts = await session.scalars(
        select(Operation.receipt).where(
            Operation.task_id == task_id,
            Operation.tool == name,
            Operation.input_ref == effect_ref(name, args),
        )
    )
    return next((r for r in receipts if r and r.get("acknowledged")), None)


async def intent(
    session,
    task: Task,
    key: str,
    name: str,
    args: dict,
    *,
    connection: str | None = None,
):
    """Return a recorded result, or reserve the only outstanding write for dispatch."""
    from pydantic_ai import CallDeferred

    if existing := await session.get(Operation, (task.id, key)):
        saved = check_receipt(existing, name, args)
        if saved is not None:
            return saved
        raise CallDeferred(metadata={"operation_id": key})
    pending = await session.scalar(
        select(Operation).where(
            Operation.task_id == task.id, Operation.receipt.is_(None)
        )
    )
    if pending:
        return {
            "result": {
                "error": "PENDING_OPERATION",
                "message": "存在未核实操作，当前请求未执行。",
            }
        }
    if receipt := await acknowledged(session, task.id, name, args):
        return receipt
    if connection and await remote_conflict(session, task, connection, name, args):
        return {
            "result": {
                "error": "UNCONFIRMED_OPERATION",
                "message": "相同操作尚无确定回执。本次未执行，请核实，不得重发。",
            }
        }
    session.add(
        Operation(
            task_id=task.id,
            operation_id=key,
            tool=name,
            writer_epoch=task.writer_epoch,
            input_ref=effect_ref(name, args),
        )
    )
    return None


async def record(service, token, key: str, name: str, args: dict, result):
    """A late receipt may close its review. It cannot resurrect a revoked writer."""

    from ..storage import PendingAction
    from .coordination import locked_task
    from .pauses import clock, resolve

    async with service.db.sessions.begin() as session:
        task = await locked_task(session, token.task_id, token.owner)
        op = await session.get(Operation, (task.id, key))
        if not op or op.writer_epoch != token.epoch:
            raise ValueError("Operation ownership mismatch")
        if existing := check_receipt(op, name, args):
            return existing["result"]
        op.receipt = {"result": result}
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
