"""A read-only chat view of the authorized task transcript and current actions."""

from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, cast

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import joinedload, raiseload

from ..storage import ACTIVE, Artifact, Conversation, Task
from . import background
from .inputs import ConversationFile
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
    uploads: list[ConversationFile] = Field(default_factory=list)
    # A task stopped before its first token has no assistant bubble.
    stopped: bool = Field(default_factory=bool)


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


async def first_uploads(session, conversation: Conversation, tasks: list[Task]):
    """Uploads belong to a conversation. Display them once, at first admission."""
    if not any(t.inputs.execution_spec.get("grants") for t in tasks):
        return {}
    rows = await session.scalars(
        select(Artifact)
        .where(
            Artifact.owner_id == conversation.user_id,
            Artifact.conversation_id == conversation.id,
            Artifact.task_id == "input",
        )
        .order_by(Artifact.created_at, Artifact.id)
    )
    remaining = {row.id: row for row in rows}
    result: dict[str, list[ConversationFile]] = {}
    for task in tasks:
        if not remaining:
            break
        if task.legacy:
            continue
        grants = task.frozen_grants
        matched = [
            key for key, row in remaining.items() if grants.get(key) == row.grant
        ]
        if matched:
            result[task.id] = [
                ConversationFile.from_artifact(remaining.pop(key)) for key in matched
            ]
    return result


async def task_messages(session, task: Task, live=None) -> list[Message]:
    """One admitted user request and at most one assistant reply per root task."""
    steps = await task_steps(session, task, live)
    if task.legacy:
        return archived_messages(steps, task.id)
    if task.is_report:
        parts: list[ChatText | ChatTool] = [
            part
            for step in steps
            if step["role"] == "assistant"
            for part in step["content"]
        ]
        if task.outcome and task.outcome != "succeeded":
            # A failed or interrupted review cannot hide the actual outcome.
            labels = {
                "succeeded": "已完成",
                "cancelled": "已停止",
                "failed": "失败",
                "expired": "已超时",
            }
            lines = ["**后台任务回报**（自动汇总未完成）"]
            for item in await background.reports(session, task):
                label = labels[item["status"]]
                lines.append(f"**{item['name']} · {label}**\n\n{item['result']}")
                if item["truncated"]:
                    lines.append("内容已截取，完整结果可在任务详情查看。")
            parts = [ChatText(type="text", text="\n\n".join(lines))]
        elif not parts and (summary := (task.resolution or {}).get("summary")):
            parts = [ChatText(type="text", text=summary)]
        return [
            ChatAssistant(
                id=f"{task.id}:assistant",
                task_id=task.id,
                timestamp=milliseconds(task.created_at),
                status=cast(TaskStatus, task.status),
                content=parts,
            )
        ]
    # A tool can also append UserPromptPart. Only the admitted prompt is the
    # user's message. Neither model context nor an attached document is a turn.
    user = ChatUser(
        id=f"{task.id}:user",
        task_id=task.id,
        timestamp=milliseconds(task.created_at),
        content=task.prompt,
        quote=task.inputs.request_body.get("quote"),
        request_id=task.request_key,
        stopped=task.outcome == "cancelled",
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


def archived_messages(
    rows: list[dict],
    task_id: str | None = None,
    *,
    inherited: dict[str, ConversationFile] | None = None,
) -> list[Message]:
    """Read frozen bubbles and pre-platform imports. Never inherit navigation IDs."""
    messages: list[Message] = []
    inherited = inherited or {}
    pending: dict[str, ChatTool] = {}
    reply = None
    for row in rows:
        role, content = row.get("role"), row.get("content", [])
        key = f"{task_id or 'history'}:{len(messages)}"
        stamp = row.get("timestamp") or 0
        if role == "user":
            pending.clear()
            reply = None
            upload_ids = row.get("upload_ids") if inherited else None
            messages.append(
                ChatUser(
                    id=key,
                    task_id=task_id,
                    timestamp=stamp,
                    content=_text(content),
                    quote=row.get("quote"),
                    stopped=row.get("stopped") is True,
                    uploads=[
                        inherited[file_id]
                        for file_id in upload_ids
                        if isinstance(file_id, str) and file_id in inherited
                    ]
                    if isinstance(upload_ids, list)
                    else [],
                )
            )
        elif role == "toolResult":
            if call := pending.pop(row.get("toolCallId", ""), None):
                call.result = _text(content)
                call.isError = bool(row.get("isError"))
        elif role == "assistant":
            # A frozen bubble already has its final status. Only legacy raw
            # tool fragments without a status belong to the preceding reply.
            if "status" in row:
                reply = None
                pending.clear()
            if reply is None:
                reply = ChatAssistant(
                    id=key,
                    task_id=task_id,
                    timestamp=stamp,
                    content=[],
                    status=row.get("status", "succeeded"),
                )
                # Older frozen turns recorded the outcome only on the reply.
                if (
                    reply.status == "cancelled"
                    and messages
                    and not row.get("is_report")
                ):
                    question = messages[-1]
                    if isinstance(question, ChatUser):
                        question.stopped = True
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
    *,
    include_snippets: bool,
) -> dict[str, str | None]:
    needle = query.strip().casefold()

    def excerpt(text: str) -> str | None:
        folded = text.casefold()
        index = folded.find(needle)
        if index < 0:
            return None
        # Case folding can expand a character (e.g. ß), shifting the original hit.
        if len(folded) != len(text):
            offset = 0
            for index_in_text, char in enumerate(text):
                offset += len(char.casefold())
                if offset > index:
                    index = index_in_text
                    break
        start = max(0, index - 5)
        end = index + len(needle) + 24
        context = " ".join(text[start:end].split())
        return ("…" if start else "") + context + ("…" if end < len(text) else "")

    def match(messages: list[Message]) -> str | None:
        for message in messages:
            if isinstance(message, ChatUser):
                found = excerpt(message.content) or excerpt(message.quote or "")
                if found:
                    return found
            else:
                for part in message.content:
                    if part.type == "text" and (found := excerpt(part.text)):
                        return found
        return None

    scope = (
        Conversation.user_id == owner_id,
        Conversation.archived == archived,
        Conversation.workflow_draft_id.is_(None),
    )
    hits: dict[str, str | None] = {}
    async with manager.db.sessions() as session:
        chats = await session.stream(
            select(Conversation.id, Conversation.title, Conversation.legacy_messages)
            .where(*scope)
            .execution_options(yield_per=32)
        )
        async for cid, title, history in chats:
            if needle in title.casefold():
                hits[cid] = None
                if not include_snippets:
                    continue
            if snippet := match(archived_messages(history)):
                hits[cid] = snippet

        # Only search chat bubbles. Raw Harness logs also contain internal
        # prompts, delegated work, tool arguments and private receipts.
        tasks = await session.stream_scalars(
            select(Task)
            .join(Conversation, Conversation.id == Task.conversation_id)
            .options(joinedload(Task.inputs), raiseload(Task.version))
            .where(*scope, Task.owner_id == owner_id, Task.foreground)
            .order_by(Task.created_at.desc())
            .execution_options(yield_per=32)
        )
        async for task in tasks:
            cid = task.conversation_id
            if cid in hits and (not include_snippets or hits[cid] is not None):
                continue
            if await is_disconnected():
                break
            # The admitted prompt is already on the root. A match needs
            # no Harness read. Imports only show their frozen messages.
            snippet = None if task.legacy or task.is_report else excerpt(task.prompt)
            if not snippet:
                snippet = match(await task_messages(session, task, manager.live))
            if snippet:
                hits[cid] = snippet
    return hits


async def snapshot_for(
    manager, conversation: Conversation, task_id: str | None = None
) -> Snapshot:
    messages: list[Message] = []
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
        roots = query.where(Task.foreground)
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
        uploads = {}
        if not task_id:
            inherited = {}
            if ids := (conversation.session_fork or {}).get("input_ids"):
                rows = await session.scalars(
                    select(Artifact).where(
                        Artifact.owner_id == owner,
                        Artifact.task_id == "input",
                        Artifact.id.in_(ids),
                    )
                )
                inherited = {
                    row.id: ConversationFile.from_artifact(row) for row in rows
                }
            messages = archived_messages(
                conversation.legacy_messages, inherited=inherited
            )
            uploads = await first_uploads(session, conversation, tasks)
        for task in tasks:
            turn = await task_messages(session, task, manager.live)
            if task.id in uploads and isinstance(turn[0], ChatUser):
                turn[0].uploads = uploads[task.id]
            messages.extend(turn)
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
