"""Bind one active guest to a task. Keep VM work outside database transactions."""

import asyncio
import hashlib
import re
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from weakref import WeakValueDictionary

from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from ..logging import failure
from ..storage import Artifact, SandboxBinding, Task, now_utc
from . import boxes, workfiles
from .artifacts import collected_outputs
from .coordination import (
    Claim,
    NoLongerActive,
    authorized,
    locked_task,
    require_resources,
)
from .operations import outstanding
from .skills import bound_packages, safe_path, unpack
from .tool_errors import PlatformToolError

CAPACITY_WAIT_SECONDS = 15


def check_execution(task: Task) -> None:
    if "execution" not in task.definition.get("tools", []):
        raise PlatformToolError("EXECUTION_DENIED", "本任务未获文件写入或执行权限。")


async def latest(session: AsyncSession, tid: str):
    return await session.scalar(
        select(SandboxBinding)
        .where(SandboxBinding.task_id == tid)
        .order_by(SandboxBinding.generation.desc())
        .limit(1)
    )


def stage(
    root: Path, skills: list, inputs: list, seed: Path | None, limit: int
) -> None:
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for folder in ("inputs", "skills", "seed"):
        (root / folder).mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, files in skills:
        if safe_path(name) != name or "/" in name:
            raise ValueError("Invalid skill name")
        unpack(files, root / "skills" / name)
    for grant, path in inputs:
        name = grant["name"]
        if (
            name != safe_path(name)
            or "/" in name
            or not re.fullmatch(r"[a-zA-Z0-9_-]+", grant["id"])
        ):
            raise ValueError("Invalid input name")
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != grant["digest"]:
            raise ValueError("Input changed")
        workfiles.install_blob(root / "inputs" / grant["id"] / name, data)
    if seed:
        data = seed.read_bytes()
        if hashlib.sha256(data).hexdigest() != seed.stem:
            raise ValueError("Checkpoint changed")
        workfiles.validate_archive(data, limit)
        workfiles.install_blob(root / "seed" / "workspace.zip", data)


class Sandboxes:
    def __init__(self, service):
        self.db = service.db
        self.settings = service.settings
        self.data = service.settings.data_dir.resolve()
        self.limit = service.settings.sandbox_checkpoint_mib * 1024**2
        self.boxes = boxes.Boxes(service.settings)
        self.capacity = asyncio.Condition()
        self.waiting: set[str] = set()
        self.gates: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def gate(self, tid: str) -> asyncio.Lock:
        return self.gates.setdefault(tid, asyncio.Lock())

    async def reserve(self, token: Claim) -> SandboxBinding:
        """The condition is only a wakeup. Active database bindings own capacity."""
        deadline = asyncio.get_running_loop().time() + CAPACITY_WAIT_SECONDS
        async with self.capacity:
            while not (binding := await self.try_reserve(token)):
                self.waiting.add(token.task_id)
                try:
                    async with asyncio.timeout_at(deadline):
                        await self.capacity.wait()
                except TimeoutError:
                    raise PlatformToolError(
                        "SANDBOX_BUSY", "沙盒名额已满，本次操作未执行。请稍后再试。"
                    ) from None
                finally:
                    self.waiting.discard(token.task_id)
            return binding

    async def try_reserve(self, token: Claim) -> SandboxBinding | None:
        async with self.db.sessions.begin() as session:
            task = await authorized(session, token)
            check_execution(task)
            if await outstanding(session, task.id):
                raise PlatformToolError("PENDING_OPERATION", "请先核实上一项操作。")
            last = await latest(session, task.id)
            if last and last.generation == token.epoch:
                if last.released_at or last.evidence.get("closing"):
                    raise NoLongerActive
                return last
            if last and not last.released_at:
                raise ValueError("Previous writer still owns a VM")
            # Also serialize new admissions across PostgreSQL connections.
            # An unconfirmed shutdown, even after a crash, still consumes a slot.
            if session.get_bind().dialect.name == "postgresql":
                await session.execute(
                    text(
                        "SELECT pg_advisory_xact_lock("
                        "hashtextextended('orchmesh.vm.slots', 0))"
                    )
                )
            used = await session.scalar(
                select(func.count(SandboxBinding.task_id)).where(
                    SandboxBinding.released_at.is_(None)
                )
            )
            if used is None or used >= self.settings.max_active_sandboxes:
                return None
            item = SandboxBinding(
                task_id=task.id,
                generation=token.epoch,
                creation_key=f"orch-{task.id}-{token.epoch}",
                checkpoint_ref=(
                    last.checkpoint_ref
                    if last
                    else task.inputs.execution_spec.get("checkpoint")
                ),
                evidence={"policy": boxes.policy(self.settings)},
            )
            session.add(item)
            return item

    async def prepare(
        self, token: Claim, binding: SandboxBinding, root: Path
    ) -> list[str]:
        """Add only grants the caller has collected. Never replace a running disk."""
        first = not binding.instance_id
        installed = set(binding.evidence.get("inputs", []))
        inputs = []
        skills = []
        async with self.db.sessions.begin() as session:
            task = await authorized(session, token)
            await require_resources(session, task)
            if first:
                revisions = await bound_packages(
                    session, task.definition.get("skills", [])
                )
                skills = [(rev.definition["name"], rev.files) for rev in revisions]
            grants = task.inputs.execution_spec["grants"]
            fixed = {g["id"]: g for g in grants}
            sources = await collected_outputs(
                session, task.owner_id, task.conversation_id, [task.id]
            )
            rows = await session.scalars(
                select(Artifact).where(
                    Artifact.owner_id == task.owner_id,
                    Artifact.id.in_(fixed.keys())
                    | (
                        (Artifact.conversation_id == task.conversation_id)
                        & Artifact.task_id.in_(sources)
                    ),
                )
            )
            available = set()
            for source in rows:
                grant = {"id": source.id, "name": source.name, "digest": source.digest}
                if fixed.pop(source.id, grant) != grant:
                    raise ValueError("Input changed")
                available.add(source.id)
                if first or source.id not in installed:
                    inputs.append((grant, source.path))
            if fixed or not installed.issubset(available):
                raise ValueError("Input no longer authorized")
        seed = None
        if first and (ref := binding.checkpoint_ref):
            if not re.fullmatch("[0-9a-f]{64}", ref):
                raise ValueError("Invalid checkpoint")
            seed = self.data / "checkpoints" / (ref + ".zip")
        if first or inputs:
            await asyncio.to_thread(stage, root, skills, inputs, seed, self.limit)
        return sorted(available)

    async def open(self, token: Claim, binding: SandboxBinding):
        name = binding.creation_key
        root = self.data / "grants" / name
        config = binding.evidence["policy"]
        if config != boxes.policy(self.settings):
            raise ValueError("VM configuration changed")
        installed = await self.prepare(token, binding, root)
        attached = await self.boxes.acquire(name, binding.instance_id, root, config)
        if not binding.instance_id and binding.checkpoint_ref:
            await workfiles.restore(attached.workspace)
        async with self.db.sessions.begin() as session:
            # Also remember a newly booted shim if stop raced with startup.
            task = await locked_task(session, token.task_id, token.owner)
            row = await latest(session, task.id)
            if not row or row.creation_key != name or row.released_at:
                raise NoLongerActive
            row.instance_id = attached.id
            row.evidence = {
                **row.evidence,
                "process": attached.process,
                "inputs": installed,
            }
        token.verify(task)
        return attached.workspace

    @asynccontextmanager
    async def workspace(self, token: Claim):
        async with self.gate(token.task_id):
            # Cancellation while waiting for capacity does not own a guest.
            binding = await self.reserve(token)
            opening = asyncio.create_task(self.open(token, binding))
            try:
                workspace = await asyncio.shield(opening)
            except asyncio.CancelledError:
                # create() may finish after cancellation. Keep the gate until the
                # reservation can be reconciled with the provider's named record.
                try:
                    await opening
                finally:
                    raise
            except (PlatformToolError, SQLAlchemyError, NoLongerActive):
                raise
            except Exception as exc:
                from boxlite import ImageError, StorageError

                failure("workspace.open", exc, task_id=token.task_id)
                if isinstance(exc, (StorageError, ImageError)):
                    raise PlatformToolError(
                        "SANDBOX_STORAGE",
                        "未执行请求。请检查沙盒镜像是否完整、存储空间和访问权限。",
                    ) from None
                raise PlatformToolError(
                    "WORKSPACE_UNAVAILABLE",
                    "沙盒不可用，未执行请求。请检查本机镜像、权限和资源。",
                ) from None
            yield workspace

    async def snapshot(self, binding: SandboxBinding, root: Path) -> dict:
        config = binding.evidence["policy"]
        if config != boxes.policy(self.settings):
            raise ValueError("VM configuration changed")
        attached = await self.boxes.acquire(
            binding.creation_key, binding.instance_id, root, config
        )
        data, skipped = await workfiles.pack(attached.workspace, ".", self.limit)
        digest = await asyncio.to_thread(
            workfiles.checkpoint, self.data, data, self.limit
        )
        return {"candidate": digest, "process": attached.process, "skipped": skipped}

    @staticmethod
    def result(binding: SandboxBinding | None) -> dict:
        state = {}
        if binding:
            if binding.checkpoint_ref:
                state["checkpoint"] = binding.checkpoint_ref
            if binding.evidence.get("error"):
                state["workspace_error"] = True
            if skipped := binding.evidence.get("skipped"):
                state["skipped_files"] = skipped
        return state

    async def release(
        self, tid: str, token: Claim | None = None, *, save: bool = False
    ) -> dict | None:
        """Return None until exit is established. Keep the last good seed on failure."""
        async with self.gate(tid):
            async with self.db.sessions.begin() as session:
                task = await locked_task(session, tid)
                if token:
                    token.verify(task)
                elif not task.stop_requested_at:
                    raise NoLongerActive
                binding = await latest(session, tid)
                if not binding or binding.released_at:
                    return self.result(binding)
                pending = await outstanding(session, tid)
            name = binding.creation_key
            root = self.data / "grants" / name
            # A crash after shutdown must not boot a fresh VM or overwrite the
            # candidate. Persist the decision before issuing any stop request.
            if not binding.evidence.get("closing"):
                change = {}
                if (
                    save
                    and binding.instance_id
                    and pending not in ("write", "edit", "run_command")
                ):
                    try:
                        change = await self.snapshot(binding, root)
                    except Exception as exc:
                        failure("workspace.seal", exc, task_id=tid)
                        change = {"error": True}
                async with self.db.sessions.begin() as session:
                    await locked_task(session, tid)
                    binding = await latest(session, tid)
                    if not binding or binding.released_at:
                        return self.result(binding)
                    binding.evidence = {**binding.evidence, **change, "closing": True}
            proof = await self.boxes.stop(name, binding.instance_id, binding.evidence)
            if proof is None:
                return None
            if root.exists():
                await asyncio.to_thread(shutil.rmtree, root)
            async with self.db.sessions.begin() as session:
                await locked_task(session, tid)
                row = await latest(session, tid)
                if not row or row.creation_key != name:
                    raise NoLongerActive
                if not row.released_at:
                    row.released_at = now_utc()
                    row.evidence = {**row.evidence, "stop": proof}
                    row.checkpoint_ref = row.evidence.get(
                        "candidate", row.checkpoint_ref
                    )
                state = self.result(row)
            # Only wake waiters once the release is visible in PostgreSQL.
            async with self.capacity:
                self.capacity.notify_all()
            return state
