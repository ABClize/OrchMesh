"""Only receipts from present can publish a new download."""

import asyncio
import hashlib
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import aliased

from ..storage import Artifact, Delegation, Operation, Task
from ..workspace import MAX_FILE
from .workfiles import install_blob, read_guest, workspace_path


def collected_outputs(owner, cid, callers):
    """Only a completed, explicitly collected delivery crosses a task boundary."""
    caller = aliased(Task)
    return (
        select(Task.id)
        .join(Delegation, Delegation.target_id == Task.id)
        .join(caller, caller.id == Delegation.caller_id)
        .where(
            caller.id.in_(callers),
            caller.owner_id == owner,
            caller.conversation_id == cid,
            caller.root_id == Task.root_id,
            Task.owner_id == owner,
            Task.conversation_id == cid,
            Task.outcome == "succeeded",
            Delegation.collected_at.is_not(None),
        )
    )


async def capture(
    data_dir: Path, ws, task_id: str, key: str, files: list[dict]
) -> dict:
    result = []
    for index, file in enumerate(files):
        relative = workspace_path(file["path"])
        data = await read_guest(ws, "/workspace/" + relative, MAX_FILE)
        name = Path(relative).name
        digest = hashlib.sha256(data).hexdigest()
        identifier = str(
            uuid.uuid5(uuid.NAMESPACE_URL, f"{task_id}/{key}/{index}/{digest}")
        )
        await asyncio.to_thread(
            install_blob, data_dir / "artifacts" / identifier / name, data
        )
        result.append(
            {
                "id": identifier,
                "name": name,
                "description": file.get("description"),
                "size": len(data),
                "digest": digest,
                "path": f"@artifacts/{identifier}/{name}",
            }
        )
    return {"kind": "orchmesh.files.v1", "files": result}


async def publish(session, data_dir: Path, task: Task) -> None:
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
            identifier = item["id"]
            session.add(
                Artifact(
                    id=identifier,
                    owner_id=task.owner_id,
                    task_id=task.id,
                    conversation_id=task.conversation_id,
                    name=item["name"],
                    digest=item["digest"],
                    size=item["size"],
                    path=str(data_dir / "artifacts" / identifier / item["name"]),
                )
            )
