"""Task-local Harness branches, kept on the caller's business transaction."""

from copy import deepcopy
from typing import Any

from pydantic_ai import Conversation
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
        return Conversation(conversation_id=task.session_id)
    if bool(conversation.deferred_tool_requests) != resuming:
        raise ValueError("Stale conversation boundary")
    # A fork at the tip copies the predecessor's usage. Keep all the linked
    # messages and store metadata, but charge the new task only for its own work.
    if not resuming:
        conversation.usage = RunUsage()
    return conversation


async def save(session: AsyncSession, task: Task, conversation: Conversation) -> dict:
    if conversation.conversation_id != task.session_id:
        raise ValueError("Wrong session")
    entries = await (await store(session)).save(
        deepcopy(conversation), scope=str(task.owner_id)
    )
    if not entries:
        raise ValueError("No conversation entries")
    return {"head": entries[-1].id, "source_session": task.session_id}
