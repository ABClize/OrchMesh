"""Retire task containers after output is sealed, retaining persistent workspaces."""

import asyncio
import hashlib
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from ..logging import failure
from ..storage import Artifact, Database, Task
from ..workspace import MAX_FILE
from ..workspace_access import read_file
from .sandbox import Sandboxes

TERMINAL = ("completed", "failed", "stopped", "waiting_message")


class TaskWorkspaces:
    def __init__(self, db: Database, sandboxes: Sandboxes, busy: Callable[[str], bool]):
        self.db, self.sandboxes, self.busy = db, sandboxes, busy

    async def prepare(self, task: Task) -> None:
        """Finish prior container cleanup before rebinding a conversation directory."""
        if task.parent_id:
            return
        async with self.db.sessions() as session:
            previous = list(
                await session.scalars(
                    select(Task.id).where(
                        Task.conversation_id == task.conversation_id,
                        Task.owner_id == task.owner_id,
                        Task.parent_id.is_(None),
                        Task.id != task.id,
                        Task.workspace_cleaned_at.is_(None),
                        Task.status.in_(TERMINAL),
                        Task.session_end_seq.is_not(None),
                    )
                )
            )
        for task_id in previous:
            await self.reclaim(task_id)

    async def reclaim(self, task_id: str) -> bool:
        if self.busy(task_id):
            return False
        try:
            async with self.db.sessions.begin() as session:
                task = await session.scalar(
                    select(Task).where(Task.id == task_id).with_for_update()
                )
                if (
                    not task
                    or task.workspace_cleaned_at
                    or task.status not in TERMINAL
                    or task.session_end_seq is None
                    or self.busy(task_id)
                ):
                    return False
                # Sealing and artifact registration commit together. Validate the
                # durable copies before retiring the task execution container.
                artifacts = list(
                    await session.scalars(
                        select(Artifact).where(Artifact.task_id == task_id)
                    )
                )
                root = self.sandboxes.root(task_id)
                for artifact in artifacts:
                    relative = str(Path(artifact.path).relative_to(root / "artifacts"))
                    data = await asyncio.to_thread(
                        read_file, root / "artifacts", relative, MAX_FILE
                    )
                    if (
                        len(data) != artifact.size
                        or hashlib.sha256(data).hexdigest() != artifact.digest
                    ):
                        raise ValueError("Durable artifact is missing or changed")
                await self.sandboxes.release(task_id)
                for name in ("skills", "ssh"):
                    path = root / name
                    if path.exists() or path.is_symlink():
                        await asyncio.to_thread(shutil.rmtree, path)
                (root / ".workspace-initializing").unlink(missing_ok=True)
                task.workspace_cleaned_at = datetime.now(UTC).isoformat()
            return True
        except Exception as error:
            # A Docker/storage outage must not turn a committed successful Task
            # into a failed run. The durable marker remains unset for startup retry.
            failure("task.workspace_cleanup_failed", error, task_id=task_id)
            return False

    async def reclaim_terminal(self) -> None:
        async with self.db.sessions() as session:
            ids = list(
                await session.scalars(
                    select(Task.id).where(
                        Task.workspace_cleaned_at.is_(None),
                        Task.status.in_(TERMINAL),
                        Task.session_end_seq.is_not(None),
                    )
                )
            )
        for task_id in ids:
            await self.reclaim(task_id)
