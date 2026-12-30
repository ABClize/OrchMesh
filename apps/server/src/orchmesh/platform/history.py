"""Task-local Harness branches, kept on the caller's business transaction."""

import zlib
from dataclasses import replace
from typing import Any

from pydantic_ai import Conversation
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
    repair_messages,
)
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Task
from .context import is_prompt
from .operations import UNKNOWN_RECEIPT
from .outputs import delivery


async def store(session: AsyncSession) -> PostgresConversationStore:
    conn = await session.connection()
    native: Any = (await conn.get_raw_connection()).driver_connection
    if not native.is_in_transaction():
        # Asyncpg starts the transaction lazily on the first SQL statement.
        await session.execute(text("SELECT 1"))
    if not native.is_in_transaction():
        raise RuntimeError("History requires the active business connection")
    return PostgresConversationStore(connection=native, table="orchmesh_ai")


async def initialize(db):
    async with db.sessions.begin() as session:
        # Ask the official store to provision/verify its own schema at startup.
        await (await store(session)).load("startup", scope="system")


async def open_branch(session, task: Task) -> None:
    prefix = task.inputs.start_after_entry
    if prefix is None:
        return
    source = task.inputs.execution_spec["source_session"]
    if not source or not task.foreground:
        raise ValueError("Missing conversation parent")
    conversation = await (await store(session)).fork(
        source,
        from_entry=prefix,
        new_conversation_id=task.session_id,
        scope=str(task.owner_id),
        source_scope=str(task.owner_id),
    )
    if conversation.deferred_tool_requests:
        raise ValueError("A pending turn cannot be inherited")


async def load(session: AsyncSession, task: Task, *, resuming: bool) -> Conversation:
    conversation = await (await store(session)).load(
        task.session_id, scope=str(task.owner_id)
    )
    if conversation is None:
        if task.inputs.start_after_entry or resuming:
            raise ValueError("Required history is not available")
        return Conversation(conversation_id=task.session_id, new_message_index=0)
    if bool(conversation.deferred_tool_requests) != resuming:
        raise ValueError("Stale conversation boundary")
    # A fork at the tip copies the predecessor's usage. Keep all the linked
    # messages and store metadata, but charge the new task only for its own work.
    if not resuming and task.inputs.start_after_entry:
        conversation.usage = RunUsage()
    return conversation


def _receipt(part: ToolReturnPart) -> ToolReturnPart | None:
    if part.outcome != "success":
        return None
    if part.tool_name == "ask_user_question":
        return part
    if part.tool_name == "present":
        return delivery(part)
    data = part.content
    if not isinstance(data, dict):
        return None
    if data.get("kind") == UNKNOWN_RECEIPT and data.get("unknown") is True:
        return replace(
            part, content={"unknown": True, "message": "结果未核实，不得重发。"}
        )
    if part.tool_name in {
        "save_agent_draft",
        "list_agent_drafts",
        "save_skill_draft",
    } and data.get("draft_id"):
        return replace(
            part,
            metadata=None,
            content={
                k: data[k]
                for k in (
                    "kind",
                    "draft_id",
                    "status",
                    "revision",
                    "version",
                    "name",
                    "action",
                )
                if k in data
            },
        )
    return None


def has_results(messages: list[ModelMessage]) -> bool:
    """Only a visibility hint. Authorization is checked on each lookup."""
    return any(
        isinstance(part, ToolReturnPart)
        and part.outcome == "success"
        and (
            part.tool_name.startswith("mcp__")
            or part.tool_name in {"get_task_result", "run_command"}
        )
        for m in messages
        if isinstance(m, ModelRequest)
        for part in m.parts
    )


def _report_request(message: ModelMessage) -> bool:
    return (
        isinstance(message, ModelRequest)
        and (message.metadata or {}).get("orchmesh_report") is True
    )


def completed(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Keep exchanges and confirmed receipts only. Pair each batch locally.

    A later task or resumed run can reuse an earlier call ID. Match returns
    only to the preceding response, including split batches after a pause.
    """
    projected: list[ModelMessage] = []
    pending = set()
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            if is_prompt(message):
                pending.clear()
                if _report_request(message):
                    continue
                projected.append(
                    ModelRequest(
                        parts=[
                            p for p in message.parts if isinstance(p, UserPromptPart)
                        ],
                        timestamp=message.timestamp,
                    )
                )
                continue
            receipts = []
            for part in message.parts:
                if isinstance(part, ToolReturnPart) and (receipt := _receipt(part)):
                    pending.add((part.tool_call_id, part.tool_name))
                    receipts.append(receipt)
            if receipts:
                projected.append(
                    ModelRequest(parts=receipts, timestamp=message.timestamp)
                )
        else:
            calls = [p for p in message.parts if isinstance(p, ToolCallPart)]
            kept = [
                p if p.tool_name == "ask_user_question" else replace(p, args={})
                for p in calls
                if (p.tool_call_id, p.tool_name) in pending
            ]
            pending.clear()
            if kept:
                projected.append(
                    ModelResponse(parts=list(kept), timestamp=message.timestamp)
                )
            elif not calls:
                text = [p for p in message.parts if isinstance(p, TextPart)]
                if text:
                    projected.append(
                        ModelResponse(parts=list(text), timestamp=message.timestamp)
                    )
    return list(reversed(projected))


def for_next_task(conversation: Conversation, inherited: int) -> Conversation:
    """Replace only the linked prefix. The active task keeps its original data."""
    messages = conversation.messages
    if not 0 <= inherited <= len(messages):
        raise ValueError("Invalid history prefix")
    prefix = completed(list(messages[:inherited]))
    index = conversation.new_message_index
    if index is not None and not inherited <= index <= len(messages):
        raise ValueError("Invalid stored history boundary")
    return replace(
        conversation,
        messages=[*prefix, *messages[inherited:]],
        new_message_index=None if index is None else index - inherited + len(prefix),
    )


def boundaries(messages):
    for i, message in enumerate(messages):
        # A report after a failed first chat can lead the prefix. Otherwise
        # keep automatic replies with the preceding user exchange.
        if i == 0 or (is_prompt(message) and not _report_request(message)):
            yield i
    yield len(messages)


def run_boundaries(
    stored: list[ModelMessage], projected: list[ModelMessage], omitted: int
) -> tuple[int, int, dict[int, int]]:
    """Map PA's normalized run boundaries to original Harness entry positions."""
    # Mixed deferred batches can leave adjacent requests. Never repair pending calls.
    normalized = repair_messages(projected[omitted:], repair_last_response=False)
    originals = list(boundaries(stored))
    cuts = list(boundaries(projected))
    cut = cuts.index(omitted)
    original = originals[cut]
    mapping = {
        position: raw - original
        for position, raw in zip(boundaries(normalized), originals[cut:], strict=True)
        if position != raw - original
    }
    return len(normalized), original, mapping


def pack(conversation: Conversation) -> bytes:
    """DBOS must replay the same input, including the deferred calls and budget."""
    return zlib.compress(ConversationTypeAdapter.dump_json(conversation), level=3)


def unpack(data: bytes) -> Conversation:
    return ConversationTypeAdapter.validate_json(zlib.decompress(data))


def window(conversation: Conversation, start: int) -> Conversation:
    """Drop only stored messages. Preserve the revision and the new-message boundary."""
    index = conversation.new_message_index
    if index is None or not 0 <= start <= index <= len(conversation.messages):
        raise ValueError("Invalid stored history boundary")
    return replace(
        conversation,
        messages=conversation.messages[start:],
        new_message_index=index - start,
    )


def append_workflow_report(conversation: Conversation, text: str) -> Conversation:
    # Store as a platform-authored assistant message. No provider ID, usage,
    # model request, or synthetic user prompt belongs to this fact.
    record = ModelResponse(
        parts=[TextPart(text)], metadata={"orchmesh_workflow_report": True}
    )
    return replace(conversation, messages=[*conversation.messages, record])


async def save(session: AsyncSession, task: Task, conversation: Conversation) -> dict:
    if conversation.conversation_id != task.session_id:
        raise ValueError("Wrong session")
    # A serialized prefix might be mistaken for an edit by the store. Submit
    # a zero-prefix window so it appends to the exact revision we ran on.
    delta = window(conversation, conversation.new_message_index or 0)
    entries = await (await store(session)).save(delta, scope=str(task.owner_id))
    if not entries:
        # An approved tool can immediately defer again for receipt review.
        # The store advanced its revision and pending batch without appending
        # a message. A pause needs no new delivery cursor.
        if (
            conversation.revision is not None
            and not delta.messages
            and delta.deferred_tool_requests is not None
        ):
            return {}
        raise ValueError("No conversation entries")
    return {"head": entries[-1].id, "source_session": task.session_id}
