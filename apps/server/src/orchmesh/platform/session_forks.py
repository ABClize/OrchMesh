"""Authorize an immutable prefix and its file grants at the same task boundary."""

from fastapi import HTTPException
from sqlalchemy import or_, select

from ..storage import Artifact, Conversation, Task
from .chat import ChatUser, first_uploads, task_messages
from .sharing import collected_outputs, revoked_root_files


async def freeze_fork(settings, session, source: Conversation, task_id: str | None):
    rows = list(
        await session.scalars(
            select(Task)
            .where(
                Task.owner_id == source.user_id,
                Task.conversation_id == source.id,
                Task.parent_id.is_(None),
            )
            .order_by(Task.created_at, Task.id)
        )
    )
    if task_id:
        point = next((i for i, t in enumerate(rows) if t.id == task_id), None)
        if point is None:
            raise HTTPException(404, "Task not found in this conversation")
        rows = rows[: point + 1]
    selected = rows[-1] if rows else None
    inherited = source.session_fork or {}
    cursor = (selected.resolution or {}) if selected else inherited
    allowed = [t.id for t in rows if t.outcome == "succeeded" or t.legacy]
    # A historical fork cannot acquire files uploaded or produced after that turn.
    fixed = set(inherited.get("input_ids", []))
    if selected:
        fixed.update(selected.frozen_grants)
    fixed -= await revoked_root_files(session, source.user_id, fixed)
    owned = Artifact.conversation_id == source.id
    files = or_(
        owned & Artifact.task_id.in_(allowed),
        owned
        & Artifact.task_id.in_(
            await collected_outputs(session, source.user_id, source.id, allowed)
        ),
        Artifact.id.in_(fixed),
    )
    if not task_id or source.legacy:
        files = or_(files, owned & (Artifact.task_id == "input"))
    ids = list(
        await session.scalars(
            select(Artifact.id)
            .where(Artifact.owner_id == source.user_id, files)
            .order_by(Artifact.id)
        )
    )
    messages = list(source.legacy_messages)
    uploads = await first_uploads(session, source, rows)
    for task in rows:
        for message in await task_messages(session, task):
            row = message.model_dump(exclude={"id", "task_id", "request_id", "uploads"})
            if isinstance(message, ChatUser) and task.id in uploads:
                row["upload_ids"] = [file.id for file in uploads[task.id]]
            messages.append(row)
    binding = {"input_ids": ids, "source_task_id": selected.id if selected else None}
    if not source.legacy:
        binding.update(
            {k: cursor.get(k) for k in ("head", "source_session", "checkpoint")}
        )
    notice = source.history_notice
    if messages and not binding.get("head"):
        notice = "保留记录与已授权文件。模型从新消息开始。"
    return binding, messages, notice
