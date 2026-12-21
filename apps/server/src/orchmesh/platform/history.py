"""Task-local Harness branches, kept on the caller's business transaction."""

import zlib
from dataclasses import replace
from typing import Any

from pydantic_ai import Conversation
from pydantic_ai.conversation import ConversationTypeAdapter
from pydantic_ai.messages import (
    CapabilityLoadDeltaPart,
    InstructionBaselinePart,
    InstructionDeltaPart,
    LoadCapabilityReturnPart,
    ModelRequest,
    NativeToolSearchReturnPart,
    ToolAvailabilityDeltaPart,
    ToolReturnPart,
    ToolSearchReturnPart,
)
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Task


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
    if not source or task.parent_id:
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
    if not resuming:
        conversation.usage = RunUsage()
    return conversation


def for_next_task(conversation: Conversation, inherited: int) -> Conversation:
    """Keep calls paired, but discard previous tasks' transient model configuration.

    Pydantic AI replays typed evidence from history. Project only the inherited
    prefix, never the current task's paused requests or the stored Harness log.
    """
    messages = list(conversation.messages)
    if not 0 <= inherited <= len(messages):
        raise ValueError("Invalid history prefix")
    for i, message in enumerate(messages[:inherited]):
        if not isinstance(message, ModelRequest):
            # Native search records its matches on the provider's response.
            if any(isinstance(p, NativeToolSearchReturnPart) for p in message.parts):
                messages[i] = replace(
                    message,
                    parts=[
                        replace(
                            p, content={"discovered_tools": []}, provider_details=None
                        )
                        if isinstance(p, NativeToolSearchReturnPart)
                        else p
                        for p in message.parts
                    ],
                )
            continue
        parts = []
        for part in message.parts:
            if isinstance(
                part,
                (
                    CapabilityLoadDeltaPart,
                    ToolAvailabilityDeltaPart,
                    InstructionBaselinePart,
                    InstructionDeltaPart,
                ),
            ):
                continue
            if isinstance(part, (LoadCapabilityReturnPart, ToolSearchReturnPart)):
                part = ToolReturnPart(
                    part.tool_name,
                    "上次任务已结束，按需重新加载。",
                    part.tool_call_id,
                    timestamp=part.timestamp,
                )
            parts.append(part)
        messages[i] = replace(message, parts=parts, instructions=None)
    return replace(conversation, messages=messages)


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


async def save(session: AsyncSession, task: Task, conversation: Conversation) -> dict:
    if conversation.conversation_id != task.session_id:
        raise ValueError("Wrong session")
    # A serialized prefix might be mistaken for an edit by the store. Submit
    # a zero-prefix window so it appends to the exact revision we ran on.
    delta = window(conversation, conversation.new_message_index or 0)
    entries = await (await store(session)).save(delta, scope=str(task.owner_id))
    if not entries:
        raise ValueError("No conversation entries")
    return {"head": entries[-1].id, "source_session": task.session_id}
