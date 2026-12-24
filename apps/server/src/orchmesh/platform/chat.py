"""A read-only chat view of the authorized task transcript and current actions."""

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import joinedload, raiseload

from ..storage import ACTIVE, Conversation, Task
from .interactions import OperationNotice, TaskActions
from .transcript import ChatTool, milliseconds, task_steps
from .views import human_actions, open_actions, operation_notices

TaskStatus = Literal[
    "accepted",
    "running",
    "waiting",
    "cancelling",
    "succeeded",
    "failed",
    "cancelled",
    "expired",
]


class ChatText(BaseModel):
    type: Literal["text", "reasoning"]
    text: str


class ChatMessage(BaseModel):
    id: str
    task_id: str | None = None
    timestamp: int


class ChatUser(ChatMessage):
    role: Literal["user"] = "user"
    content: str
    quote: str | None = None
    request_id: str | None = None


class ChatAssistant(ChatMessage):
    role: Literal["assistant"] = "assistant"
    content: list[ChatText | ChatTool]
    status: TaskStatus


Message = Annotated[ChatUser | ChatAssistant, Field(discriminator="role")]


class Snapshot(BaseModel):
    messages: list[Message]
    status: TaskStatus | Literal["idle"]
    task_id: str | None
    pending_actions: list[TaskActions] = Field(default_factory=list)
    notices: list[OperationNotice] = Field(default_factory=list)
    read_only: bool = False
    history_notice: str | None = None
    error: str | None = None


def _text(content: str | list) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(p["text"] for p in content if p.get("type") == "text")


async def task_messages(session, task: Task, live=None) -> list[Message]:
    """One admitted user request and at most one assistant reply per root task."""
    steps = await task_steps(session, task, live)
    if task.legacy:
        return archived_messages(steps, task.id)
    # A tool can also append UserPromptPart. Only the admitted prompt is the
    # user's message. Neither model context nor an attached document is a turn.
    user = ChatUser(
        id=f"{task.id}:user",
        task_id=task.id,
        timestamp=milliseconds(task.created_at),
        content=task.prompt,
        quote=task.inputs.request_body.get("quote"),
        request_id=task.request_key,
    )
    responses = [step for step in steps if step["role"] == "assistant"]
    if not responses:
        return [user]
    reply = ChatAssistant(
        id=f"{task.id}:assistant",
        task_id=task.id,
        timestamp=responses[0].get("timestamp") or user.timestamp,
        status=cast(TaskStatus, task.status),
        content=[part for step in responses for part in step["content"]],
    )
    return [user, reply]


def archived_messages(rows: list[dict], task_id: str | None = None) -> list[Message]:
    """Read frozen bubbles and pre-platform imports. Never inherit navigation IDs."""
    messages: list[Message] = []
    pending: dict[str, ChatTool] = {}
    reply = None
    for row in rows:
        role, content = row.get("role"), row.get("content", [])
        key = f"{task_id or 'history'}:{len(messages)}"
        stamp = row.get("timestamp") or 0
        if role == "user":
            pending.clear()
            reply = None
            messages.append(
                ChatUser(
                    id=key,
                    task_id=task_id,
                    timestamp=stamp,
                    content=_text(content),
                    quote=row.get("quote"),
                )
            )
        elif role == "toolResult":
            if call := pending.pop(row.get("toolCallId", ""), None):
                call.result = _text(content)
                call.isError = bool(row.get("isError"))
        elif role == "assistant":
            if reply is None:
                reply = ChatAssistant(
                    id=key,
                    task_id=task_id,
                    timestamp=stamp,
                    content=[],
                    status=row.get("status", "succeeded"),
                )
                messages.append(reply)
            if isinstance(content, str):
                reply.content.append(ChatText(type="text", text=content))
                continue
            for part in content:
                kind = part.get("type")
                if kind == "toolCall":
                    call = ChatTool(
                        toolCallId=part["id"],
                        toolName=part["name"],
                        args=part.get("arguments") or {},
                    )
                    pending[call.toolCallId] = call
                    reply.content.append(call)
                elif kind == "tool-call":
                    reply.content.append(ChatTool.model_validate(part))
                elif kind in ("text", "reasoning"):
                    reply.content.append(ChatText.model_validate(part))
                elif kind == "thinking" and part.get("thinking"):
                    reply.content.append(
                        ChatText(type="reasoning", text=part["thinking"])
                    )
    return messages


async def search_conversations_for(
    manager,
    owner_id,
    query: str,
    archived: bool,
    is_disconnected: Callable[[], Awaitable[bool]],
) -> list[str]:
    needle = query.strip().casefold()

    def matches(messages: list[Message]) -> bool:
        for message in messages:
            if isinstance(message, ChatUser):
                if (
                    needle in message.content.casefold()
                    or needle in (message.quote or "").casefold()
                ):
                    return True
            elif any(
                part.type == "text" and needle in part.text.casefold()
                for part in message.content
            ):
                return True
        return False

    scope = (
        Conversation.user_id == owner_id,
        Conversation.archived == archived,
    )
    hits: set[str] = set()
    async with manager.db.sessions() as session:
        chats = await session.stream(
            select(Conversation.id, Conversation.title, Conversation.legacy_messages)
            .where(*scope)
            .execution_options(yield_per=32)
        )
        async for cid, title, history in chats:
            if needle in title.casefold() or matches(archived_messages(history)):
                hits.add(cid)

        # Only search chat bubbles. Raw Harness logs also contain internal
        # prompts, delegated work, tool arguments and private receipts.
        tasks = await session.stream_scalars(
            select(Task)
            .join(Conversation, Conversation.id == Task.conversation_id)
            .options(joinedload(Task.inputs), raiseload(Task.version))
            .where(*scope, Task.owner_id == owner_id, Task.parent_id.is_(None))
            .order_by(Task.created_at.desc())
            .execution_options(yield_per=32)
        )
        async for task in tasks:
            if task.conversation_id in hits:
                continue
            if await is_disconnected():
                break
            # The admitted prompt is already on the root. A match needs
            # no Harness read. Imports only show their frozen messages.
            if (not task.legacy and needle in task.prompt.casefold()) or matches(
                await task_messages(session, task, manager.live)
            ):
                hits.add(task.conversation_id)
    return sorted(hits)


async def snapshot_for(
    manager, conversation: Conversation, task_id: str | None = None
) -> Snapshot:
    messages = [] if task_id else archived_messages(conversation.legacy_messages)
    owner, cid = conversation.user_id, conversation.id
    async with manager.db.sessions() as session:
        # The task, Harness head and open questions must describe one commit.
        if session.get_bind().dialect.name == "postgresql":
            await session.connection(
                execution_options={"isolation_level": "REPEATABLE READ"}
            )
        query = (
            select(Task)
            .options(joinedload(Task.inputs), raiseload(Task.version))
            .where(Task.conversation_id == cid, Task.owner_id == owner)
            .order_by(Task.created_at, Task.id)
        )
        roots = query.where(Task.parent_id.is_(None))
        if task_id:
            roots = roots.where(Task.id == task_id)
        tasks = list(await session.scalars(roots))
        last = tasks[-1] if tasks else None
        pending = []
        if last and last.status in ACTIVE and last.status != "cancelling":
            tree = list(
                await session.scalars(
                    query.where(Task.root_id == last.id, Task.pause_id.is_not(None))
                )
            )
            actions = await open_actions(session, tree)
            pending = [
                TaskActions(
                    task_id=t.id,
                    parent_id=t.parent_id,
                    name=t.inputs.execution_spec["agent_name"],
                    actions=items,
                )
                for t in tree
                if (items := human_actions(actions[t.id]))
            ]
        for task in tasks:
            messages.extend(await task_messages(session, task, manager.live))
        return Snapshot(
            messages=messages,
            status=last.status if last else "idle",
            task_id=last.id if last else None,
            pending_actions=pending,
            notices=await operation_notices(session, owner, cid),
            read_only=conversation.legacy,
            history_notice=conversation.history_notice,
            error=last.error if last else None,
        )
