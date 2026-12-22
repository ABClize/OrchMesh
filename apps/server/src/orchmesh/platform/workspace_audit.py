"""Reconcile immutable workspace files. No deletion or recovery decisions."""

import errno
import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    Artifact,
    Conversation,
    Operation,
    PendingAction,
    SandboxBinding,
    Task,
    TaskInput,
)
from ..workspace_access import open_confined

_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_CHECKPOINT = re.compile(r"[0-9a-f]{64}\.zip")


@dataclass
class Audit:
    checked: int = 0
    missing: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)
    in_flight: bool = False
    deferred: list[str] = field(default_factory=list)
    skipped: int = 0


def _key(area: str, identifier: str) -> str:
    # Identifiers appear in the operator report, never arbitrary labels or paths.
    pattern = _CHECKPOINT if area == "checkpoints" else _ID
    if not pattern.fullmatch(identifier):
        raise ValueError("Invalid storage reference")
    return f"{area}/{identifier}"


def _inventory(root: Path, report: Audit) -> set[str]:
    """Only the managed slot IDs are public. Never recurse into user directories."""
    found = set()
    for area in ("artifacts", "inputs", "checkpoints"):
        try:
            fd = open_confined(root, area, directory=True)
        except FileNotFoundError:
            continue
        try:
            with os.scandir(fd) as entries:
                for entry in entries:
                    if area == "checkpoints":
                        valid = _CHECKPOINT.fullmatch(entry.name) and entry.is_file(
                            follow_symlinks=False
                        )
                    else:
                        valid = _ID.fullmatch(entry.name) and entry.is_dir(
                            follow_symlinks=False
                        )
                    if valid:
                        found.add(f"{area}/{entry.name}")
                    else:
                        report.skipped += 1
        finally:
            os.close(fd)
    return found


async def _linked_ids(session: AsyncSession) -> set[str]:
    """A missing Artifact row must never turn a borrowed file into a candidate."""
    ids = set()
    for column in (
        Conversation.session_fork["input_ids"],
        SandboxBinding.evidence["inputs"],
    ):
        for group in await session.scalars(select(column)):
            ids.update(group or [])
    for grants in await session.scalars(select(TaskInput.execution_spec["grants"])):
        ids.update(grant["id"] for grant in grants or [])
    for identifier in await session.scalars(
        select(Task.resolution["delivery"]["id"].as_string())
    ):
        if identifier:
            ids.add(identifier)
    return ids


async def audit(session: AsyncSession, root: Path) -> Audit:
    report = Audit()
    unused = _inventory(root, report)
    refs: dict[str, tuple[str, str, int | None]] = {}
    report.in_flight = bool(
        await session.scalar(
            select(
                select(Task.id).where(Task.outcome.is_(None)).exists()
                | select(SandboxBinding.task_id)
                .where(SandboxBinding.released_at.is_(None))
                .exists()
            )
        )
    )
    linked = await _linked_ids(session)
    # A present receipt can precede publication by multiple pauses. A child
    # selecting one original publishes only that file, already in linked.
    results = await session.execute(
        select(
            Operation.receipt["result"],
            Task.outcome,
            Task.resolution["delivery"]["id"].as_string(),
        )
        .outerjoin_from(Operation, Task, Task.id == Operation.task_id)
        .where(Operation.tool == "present", Operation.receipt.is_not(None))
    )
    for result, outcome, selected in results:
        if result and result.get("kind") == "orchmesh.files.v1":
            for item in result["files"]:
                key = _key("artifacts", item["id"])
                refs[key] = (f"{key}/{item['name']}", item["digest"], item["size"])
                if outcome == "succeeded" and not selected:
                    linked.add(item["id"])
    for row in await session.scalars(select(Artifact)):
        linked.discard(row.id)
        area = "inputs" if row.task_id == "input" else "artifacts"
        key = _key(area, row.id)
        relative = f"{key}/{row.name}"
        # Pre-V2 files live below the original task. Never scan the task tree
        # or follow an arbitrary database path outside the two known layouts.
        legacy = f"tasks/{row.task_id}/{relative}"
        stored = Path(row.path).absolute()
        if area == "artifacts" and stored == root / legacy:
            relative = legacy
        if stored != root / relative:
            report.invalid.append(key)
            unused.discard(key)
            continue
        refs[key] = (relative, row.digest, row.size)
    for identifier in sorted(linked):
        report.missing.append(_key("record", identifier))
        unused.discard(f"inputs/{identifier}")
        unused.discard(f"artifacts/{identifier}")
    checkpoints = select(Conversation.session_fork["checkpoint"].as_string()).union(
        select(TaskInput.execution_spec["checkpoint"].as_string()),
        select(Task.resolution["checkpoint"].as_string()),
        select(SandboxBinding.checkpoint_ref),
        select(SandboxBinding.evidence["candidate"].as_string()),
        select(PendingAction.payload["result"]["checkpoint"].as_string()).where(
            PendingAction.kind == "join"
        ),
    )
    for digest in await session.scalars(checkpoints):
        if digest:
            key = _key("checkpoints", f"{digest}.zip")
            refs[key] = (key, digest, None)
    for key, (relative, digest, size) in sorted(refs.items()):
        report.checked += 1
        unused.discard(key)
        try:
            with os.fdopen(open_confined(root, relative), "rb") as stream:
                if (
                    size is not None
                    and os.fstat(stream.fileno()).st_size != size
                    or hashlib.file_digest(stream, "sha256").hexdigest() != digest
                ):
                    report.invalid.append(key)
        except OSError as exc:
            (report.missing if exc.errno == errno.ENOENT else report.invalid).append(
                key
            )
        except ValueError:
            report.invalid.append(key)
    # A crash may leave bytes without a receipt. Do not classify them until
    # all active work is resolved and the offline scan is repeated.
    if report.in_flight:
        report.deferred = sorted(unused)
    else:
        report.candidates = sorted(unused)
    return report
