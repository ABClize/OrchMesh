"""Immutable result files. Only successful settlement publishes a download."""

import asyncio
import hashlib
import os
import re
import uuid
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from ..storage import (
    AgentDefinition,
    AgentVersion,
    Artifact,
    Delegation,
    Operation,
    Task,
    TaskInput,
)
from ..workspace import MAX_FILE
from ..workspace_access import open_confined
from .mcp_grants import agent_servers, connection_grant
from .skills import freeze_skills
from .workfiles import install_blob, read_guest, workspace_path


async def current_shares(session: AsyncSession, targets) -> list[str]:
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


async def collected_outputs(session: AsyncSession, owner, cid, callers):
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


def borrowed_sources(ids):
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


async def revoked_root_files(session: AsyncSession, owner, ids) -> set[str]:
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


def _relative_path(task_id: str, identifier: str, name: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", identifier):
        raise ValueError("Invalid file identifier")
    if "/" in name or workspace_path(name) != name:
        raise ValueError("Invalid file name")
    folder = "inputs" if task_id == "input" else "artifacts"
    return f"{folder}/{identifier}/{name}"


async def verified_bytes(data_dir: Path, row: Artifact) -> bytes:
    """Read a previously authorized grant. Never trust a stored absolute path."""
    try:
        relative = _relative_path(row.task_id, row.id, row.name)
        size, digest = row.size, row.digest
        if not 0 <= size <= MAX_FILE:
            raise ValueError("Invalid file size")
        if Path(row.path).absolute() != (data_dir / relative).absolute():
            raise ValueError("Unexpected storage path")

        def read() -> bytes:
            with os.fdopen(open_confined(data_dir, relative), "rb") as stream:
                data = stream.read(size + 1)
            if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("File changed")
            return data

        return await asyncio.to_thread(read)
    except (OSError, ValueError, TypeError):
        raise ValueError("Original file unavailable") from None


async def store(
    data_dir: Path,
    task_id: str,
    key: str,
    index: int,
    name: str,
    data: bytes,
    description: str | None = None,
) -> dict:
    """Stage immutable bytes under the same ID on a replay of this operation."""
    if task_id == "input" or len(data) > MAX_FILE:
        raise ValueError("Invalid delivery")
    digest = hashlib.sha256(data).hexdigest()
    identifier = str(
        uuid.uuid5(uuid.NAMESPACE_URL, f"{task_id}/{key}/{index}/{digest}")
    )
    relative = _relative_path(task_id, identifier, name)
    await asyncio.to_thread(install_blob, data_dir / relative, data)
    return {
        "id": identifier,
        "name": name,
        "description": description,
        "size": len(data),
        "digest": digest,
        "path": f"@artifacts/{identifier}/{name}",
    }


async def capture(
    data_dir: Path, ws, task_id: str, key: str, files: list[dict]
) -> dict:
    result = []
    for index, file in enumerate(files):
        relative = workspace_path(file["path"])
        data = await read_guest(ws, "/workspace/" + relative, MAX_FILE)
        result.append(
            await store(
                data_dir,
                task_id,
                key,
                index,
                Path(relative).name,
                data,
                file.get("description"),
            )
        )
    return {"kind": "orchmesh.files.v1", "files": result}


def publish_item(session: AsyncSession, data_dir: Path, task: Task, item: dict) -> None:
    """Register a staged file in the same transaction as its task outcome."""
    relative = _relative_path(task.id, item["id"], item["name"])
    session.add(
        Artifact(
            id=item["id"],
            owner_id=task.owner_id,
            task_id=task.id,
            conversation_id=task.conversation_id,
            name=item["name"],
            digest=item["digest"],
            size=item["size"],
            path=str(data_dir / relative),
        )
    )


async def publish(
    session, data_dir: Path, task: Task, *, only: str | None = None
) -> None:
    receipts = await session.scalars(
        select(Operation.receipt).where(
            Operation.task_id == task.id,
            Operation.tool == "present",
            Operation.receipt.is_not(None),
        )
    )
    for receipt in receipts:
        result = (receipt or {}).get("result", {})
        if result.get("kind") != "orchmesh.files.v1":
            continue
        for item in result["files"]:
            if only is None or item["id"] == only:
                publish_item(session, data_dir, task, item)
