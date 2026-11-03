"""Read-only, owner-resolved native history forks; never reconstruct model history."""

from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import or_, select

from ..config import Settings
from ..dsh.events import history
from ..storage import Artifact, Conversation, Task
from .sessions import binding, read


async def freeze_fork(
    settings: Settings, session, source: Conversation, task_id: str | None
):
    tasks = list(
        await session.scalars(
            select(Task)
            .where(
                Task.conversation_id == source.id,
                Task.owner_id == source.user_id,
                Task.parent_id.is_(None),
            )
            .order_by(Task.created_at)
        )
    )
    selected = (
        next((task for task in tasks if task.id == task_id), None)
        if task_id
        else (tasks[-1] if tasks else None)
    )
    if task_id and (selected is None or selected.owner_id != source.user_id):
        raise HTTPException(404, "Task not found in this conversation")
    inherited = source.session_fork or {}
    prefix = tasks[: tasks.index(selected) + 1] if selected else []
    boundary = None
    if selected:
        root, session_id = binding(settings, selected)
        if selected.session_id is not None:
            if selected.session_start_seq is None:
                # A stopped queued Task dispatched no input. Its empty scope
                # does not erase the conversation's preceding native prefix.
                boundary = max(
                    (
                        task.session_end_seq
                        for task in prefix[:-1]
                        if task.session_id == selected.session_id
                        and task.session_end_seq is not None
                    ),
                    default=0,
                )
                if boundary == 0 and inherited.get("root"):
                    root, session_id = Path(inherited["root"]), inherited["sessionId"]
                    boundary = inherited["boundary"] + 1
            else:
                boundary = selected.session_end_seq
            if boundary is None:
                raise HTTPException(409, "Task history is still being finalized")
            boundary -= 1
    elif inherited.get("root"):
        root, session_id = Path(inherited["root"]), inherited["sessionId"]
        boundary = inherited["boundary"]
    elif source.session_id:
        root, session_id = settings.data_dir / "dsh" / "sessions", source.session_id
    else:
        root = settings.data_dir / "users" / str(source.user_id) / "dsh" / "sessions"
        session_id = source.id
    try:
        log = await read(
            settings,
            root,
            session_id,
            0,
            boundary + 1 if boundary is not None else None,
        )
    except RuntimeError as error:
        raise HTTPException(
            503, "Native conversation history is unavailable"
        ) from error
    events = log.events
    if (
        boundary is not None
        and boundary >= 0
        and (not events or events[-1]["seq"] != boundary)
    ):
        raise HTTPException(
            409, "Native history is incomplete; the source was retained"
        )
    input_ids = list(
        await session.scalars(
            select(Artifact.id).where(
                Artifact.owner_id == source.user_id,
                or_(
                    Artifact.conversation_id == source.id,
                    Artifact.id.in_(inherited.get("input_ids", [])),
                ),
            )
        )
    )
    fork = {
        "root": str(root),
        "sessionId": session_id,
        "boundary": events[-1]["seq"] if events else -1,
        "source_conversation": source.id,
        "source_task": selected.id if selected else None,
        "input_ids": input_ids,
    }
    notice = source.history_notice if source.legacy_messages else None
    if selected and selected.session_id is None:
        notice = (
            f"此分支继承旧任务 {selected.id[:8]} 的原生日志。"
            "更早的独立任务未合并，可在原对话查看。"
        )
    if events:
        # Display snapshots retain captured artifact links. They never enter the
        # runtime; the immutable native prefix above is the model's only history.
        if selected and selected.session_id is None:
            messages = selected.messages or history(events)[0]
        else:
            messages = source.legacy_messages + [
                m for task in prefix for m in task.messages
            ]
            messages = messages or history(events)[0]
    else:
        # Retain SQL-only history for reference, with an explicit context boundary.
        messages = source.legacy_messages + [
            m for task in prefix for m in task.messages
        ]
        if messages:
            notice = (
                "原对话没有可继承的原生日志。此分支从空白上下文开始，旧历史仅供查看；"
                "本分支内的新消息会连续保留上下文。"
            )
        fork = {"input_ids": input_ids}
    return fork, messages, notice
