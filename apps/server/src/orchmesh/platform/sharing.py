"""Recheck shared results and file grants in the caller's transaction.

Current version and input grants determine which offers a caller can use.
A child delivery must be collected before use. Forwarding it also requires
that the delivery has not been made private.
"""

from collections.abc import Collection, Sequence
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..storage import (
    AgentDefinition,
    AgentVersion,
    Artifact,
    Conversation,
    Delegation,
    Task,
    TaskInput,
)
from .mcp_grants import agent_servers, connection_grant
from .skills import freeze_skills


async def current_shares(
    session: AsyncSession, targets: Collection[str] | Select[str]
) -> list[str]:
    """Only a currently callable version may offer output to another branch."""
    candidates = await session.execute(
        select(
            Task.id,
            AgentDefinition,
            Task.owner_id,
            TaskInput.execution_spec["mcp_access_id"].as_string(),
            TaskInput.execution_spec["mcps"],
            AgentVersion.id,
            AgentVersion.definition["mcps"],
            AgentVersion.definition["skills"],
        )
        .join(TaskInput, TaskInput.task_id == Task.id)
        .join(AgentVersion, AgentVersion.id == Task.version_id)
        .join(AgentDefinition, AgentDefinition.id == AgentVersion.agent_id)
        .where(
            Task.id.in_(targets),
            Task.parent_id.is_not(None),
            Task.sharing_closed_at.is_(None),
            TaskInput.request_body["share_as"].as_string().is_not(None),
            TaskInput.execution_spec["agent_id"].as_string() == AgentDefinition.id,
            AgentDefinition.archived.is_(False),
            AgentDefinition.published_version == Task.version_id,
            AgentVersion.definition["shareable"].as_boolean().is_(True),
        )
        .order_by(AgentDefinition.id, Task.id)
        .with_for_update(read=True, of=AgentDefinition)
    )
    # Lock publication pointers first, then resources as in candidate promotion.
    # The decision is valid for this transaction only, never across tool calls.
    valid = {}
    shared = []
    for tid, agent, owner, consent, actual, version, mcps, skills in candidates:
        key = (owner, version)
        if key not in valid:
            try:
                servers, grant_id = await agent_servers(
                    session, agent, version, mcps or [], owner
                )
                await freeze_skills(session, skills or [])
            except (HTTPException, ValueError):
                valid[key] = None
            else:
                valid[key] = (grant_id, [connection_grant(s) for s in servers])
        bindings = [
            {k: v for k, v in row.items() if k != "tool_loading"}
            for row in actual or []
        ]
        if valid[key] == (consent, bindings):
            shared.append(tid)
    return shared


async def collected_outputs(
    session: AsyncSession,
    owner: UUID,
    cid: str | None,
    callers: Collection[str] | Select[str],
) -> Select[str]:
    """Only a completed, explicitly collected delivery crosses a task boundary."""
    caller = aliased(Task)
    targets = (
        select(Task.id)
        .join(Delegation, Delegation.target_id == Task.id)
        .join(caller, caller.id == Delegation.caller_id)
        .where(
            caller.id.in_(callers),
            caller.owner_id == owner,
            caller.conversation_id == Task.conversation_id,
            caller.root_id == Task.root_id,
            Task.owner_id == owner,
            Task.outcome == "succeeded",
            Delegation.collected_at.is_not(None),
        )
        .correlate(None)
    )
    if cid is not None:
        targets = targets.where(Task.conversation_id == cid)
    borrowed = await current_shares(session, targets.where(Task.parent_id != caller.id))
    return targets.where((Task.parent_id == caller.id) | Task.id.in_(borrowed))


def borrowed_sources(ids: Collection[str]) -> Select[str, Task]:
    # Uploads, root outputs and a root's own children's deliveries are not loans.
    return (
        select(Artifact.id, Task)
        .select_from(Artifact)
        .join(Task, Task.id == Artifact.task_id)
        .where(
            Artifact.id.in_(ids),
            Task.owner_id == Artifact.owner_id,
            Task.conversation_id == Artifact.conversation_id,
            Task.parent_id != Task.root_id,
        )
    )


async def revoked_root_files(
    session: AsyncSession, owner: UUID, ids: Collection[str]
) -> set[str]:
    """A fork or a later root may hold a snapshot of another branch's delivery."""
    if not ids:
        return set()
    loans = (
        await session.execute(
            borrowed_sources(ids)
            .with_only_columns(Artifact.id, Task.id, Task.root_id)
            .where(Task.owner_id == owner)
        )
    ).all()
    if not loans:
        return set()
    collected = await collected_outputs(
        session, owner, None, {root for _, _, root in loans}
    )
    live = set(await session.scalars(collected))
    return {file_id for file_id, source, _ in loans if source not in live}


async def delegable_files(
    session: AsyncSession, parent: Task, ids: set[str]
) -> dict[str, dict]:
    """Intersect frozen inputs and collected outputs with their current manifests."""
    if not ids:
        return {}
    selected = parent.delegable_input_ids & ids
    selected -= await revoked_root_files(session, parent.owner_id, selected)
    frozen = parent.frozen_grants
    fixed = {key: frozen[key] for key in selected if key in frozen}
    delivered = await collected_outputs(
        session, parent.owner_id, parent.conversation_id, [parent.id]
    )
    # A delivery containing a private answer stays with its original caller.
    delivered = delivered.where(Task.sharing_closed_at.is_(None))
    rows = await session.scalars(
        select(Artifact).where(
            Artifact.owner_id == parent.owner_id,
            Artifact.id.in_(ids),
            or_(
                Artifact.id.in_(fixed.keys()),
                (Artifact.conversation_id == parent.conversation_id)
                & Artifact.task_id.in_(delivered),
            ),
        )
    )
    available = {}
    for row in rows:
        grant = row.grant
        if grant == fixed.get(row.id, grant):
            available[row.id] = grant
    return available


async def conversation_files(
    session: AsyncSession, conversation: Conversation
) -> Sequence[Artifact]:
    """The same owned, immutable files are used for the picker and admission."""
    inherited = set((conversation.session_fork or {}).get("input_ids", []))
    inherited -= await revoked_root_files(session, conversation.user_id, inherited)
    query = select(Artifact).where(Artifact.owner_id == conversation.user_id)
    # Only a worker's own explicitly published files reach the chat. Files
    # collected from nested workers stay with the worker that collected them.
    roots = select(Task.id).where(
        Task.owner_id == conversation.user_id,
        Task.parent_id.is_(None),
        Task.conversation_id == conversation.id,
        Task.outcome == "succeeded",
    )
    delivered = await collected_outputs(
        session, conversation.user_id, conversation.id, roots.where(Task.foreground)
    )
    query = query.where(
        or_(
            (Artifact.conversation_id == conversation.id)
            & or_(
                Artifact.task_id == "input",
                Artifact.task_id.in_(roots),
                Artifact.task_id.in_(delivered),
            ),
            Artifact.id.in_(inherited),
        )
    )
    return (await session.scalars(query.order_by(Artifact.id))).all()


async def shared_titles(
    session: AsyncSession, actor: Task, targets: list[Task]
) -> dict[str, str]:
    """Only expose opted-in titles for current versions with identical input grants."""
    offered = {t.id: t for t in targets if t.inputs.request_body.get("share_as")}
    if not offered:
        return {}
    valid = await current_shares(session, offered.keys())
    tasks = [offered[tid] for tid in valid]
    available = await delegable_files(
        session,
        actor,
        {key for t in tasks for key in t.inputs.request_body["input_ids"]},
    )
    return {
        t.id: t.inputs.request_body["share_as"]
        for t in tasks
        if [available.get(key) for key in t.inputs.request_body["input_ids"]]
        == t.inputs.execution_spec["grants"]
    }
