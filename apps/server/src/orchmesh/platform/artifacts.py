"""Immutable result files. Only successful settlement publishes a download."""

import asyncio
import hashlib
import os
import re
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Artifact, Operation, Task
from ..workspace import MAX_FILE
from ..workspace_access import open_confined
from .workfiles import install_blob, read_guest, workspace_path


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
