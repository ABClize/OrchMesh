"""Linux BoxLite adapter. Persist names before create. Never boot to prove exit."""

import os
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic_ai.workspaces import Workspace

from ..config import Settings
from .tool_errors import PlatformToolError

GUEST_CPUS = 1
_default_home: Path | None = None


def process_identity(pid: int) -> dict:
    if pid <= 0:
        raise ValueError("Invalid shim PID")
    # comm may contain spaces and parentheses. starttime is Linux stat field 22.
    tail = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b") ", 1)[1].split()
    return {
        "pid": pid,
        "start": tail[19].decode(),
        "boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    }


def still_running(evidence: dict) -> bool:
    try:
        return process_identity(evidence["pid"]) == evidence
    except (ProcessLookupError, FileNotFoundError):
        return False


def image_path(settings: Settings) -> Path:
    path = settings.sandbox_image_dir or settings.data_dir / "images" / "current"
    if not (path / "index.json").is_file():
        raise PlatformToolError("SANDBOX_IMAGE", "本机尚未准备沙盒镜像，请联系管理员。")
    return path.resolve(strict=True)


def policy(settings: Settings) -> dict:
    if not os.access("/dev/kvm", os.R_OK | os.W_OK) or os.getuid() == 0:
        raise PlatformToolError(
            "SANDBOX_HOST", "沙盒需要有 KVM 权限的非 root Linux 服务账号。"
        )
    return {
        "image": str(image_path(settings)),
        "hosts": settings.sandbox_dependency_hosts,
        "memory": settings.sandbox_memory_mib,
        "uid": os.getuid(),
        "gid": os.getgid(),
    }


@dataclass
class Attached:
    id: str
    workspace: Workspace
    process: dict


class Boxes:
    """One home and one SDK runtime per worker process. No fallback executor."""

    def __init__(self, settings: Settings):
        self.home = settings.data_dir.resolve() / "boxlite"
        self._runtime: Any = None
        self.handles: dict[str, Attached] = {}

    def check_home(self) -> None:
        if _default_home is not None and self.home != _default_home:
            raise RuntimeError("Changing BoxLite home requires a new process")

    def runtime(self):
        global _default_home
        if self._runtime is None:
            self.check_home()
            import boxlite

            # Harness verifies supplied handles against Boxlite.default().
            # Shutdown stops VMs but does not reset the SDK's process default.
            if _default_home is None:
                self.home.mkdir(parents=True, mode=0o700, exist_ok=True)
                boxlite.Boxlite.init_default(boxlite.Options(home_dir=str(self.home)))
                _default_home = self.home
            self._runtime = boxlite.Boxlite.default()
        return self._runtime

    @staticmethod
    def options(root: Path, config: dict):
        import boxlite as b

        # A virtio-fs device per mount exhausts x86 libkrun IRQs when the
        # guest also gets a NIC. Only this dedicated read-only tree is shared.
        if (
            root.is_symlink()
            or {path.name for path in root.iterdir()} != {"inputs", "skills", "seed"}
            or any(path.is_symlink() or not path.is_dir() for path in root.iterdir())
        ):
            raise ValueError("Expected a dedicated grant directory")
        hosts = config["hosts"]
        return b.BoxOptions(
            rootfs_path=config["image"],
            working_dir="/workspace",
            cpus=GUEST_CPUS,
            memory_mib=config["memory"],
            disk_size_gb=4,
            network=b.NetworkSpec(
                outbound=b.OutboundNetworkSpec(
                    mode="enabled" if hosts else "disabled", allow_net=hosts
                ),
                inbound=b.InboundNetworkSpec(mode="disabled"),
            ),
            volumes=[(str(root), "/mnt/grants", True)],
            user=f"{config['uid']}:{config['gid']}",
            auto_delete=0,
            detach=False,
        )

    @staticmethod
    def verify(info, config):
        hosts = config["hosts"]
        network = info.network
        if (
            info.image != "rootfs:" + config["image"]
            or info.cpus != GUEST_CPUS
            or info.memory_mib != config["memory"]
            or network.inbound.mode != "disabled"
            or network.published_ports
            or network.outbound.mode != ("enabled" if hosts else "disabled")
            or sorted(network.outbound.allow_net or []) != hosts
        ):
            raise ValueError("Unexpected VM policy")

    async def acquire(
        self, name: str, instance_id: str | None, root: Path, config: dict
    ) -> Attached:
        from pydantic_ai_harness.boxlite_sandbox import BoxLiteSandboxBackend

        runtime = self.runtime()
        info = await runtime.get_info(name)
        if info is None:
            if instance_id is not None:
                raise ValueError("Bound disk is missing")
            box = await runtime.create(self.options(root, config), name=name)
        else:
            if instance_id and info.id != instance_id:
                raise ValueError("Unexpected box identity")
            self.verify(info, config)
            current = self.handles.get(name)
            if (
                current
                and current.id == info.id
                and info.state.status == "running"
                and info.state.pid == current.process["pid"]
                and still_running(current.process)
            ):
                return current
            box = await runtime.get(info.id)
            if box is None:
                raise ValueError("Bound disk is missing")
        # Harness verifies this handle belongs to the default runtime and
        # starts it on first acquisition. Reuse that handle for every command.
        backend = BoxLiteSandboxBackend(sandbox=box)
        await backend.get_sandbox()
        info = await runtime.get_info(name)
        if (
            not info
            or info.id != box.id
            or info.state.status != "running"
            or not info.state.pid
        ):
            raise ValueError("VM not ready")
        self.verify(info, config)
        attached = Attached(
            info.id,
            Workspace(backend),
            process_identity(info.state.pid),
        )
        # Dropping the last handle would stop a live task between tool calls.
        self.handles[name] = attached
        return attached

    async def stop(
        self,
        name: str,
        instance_id: str | None,
        evidence: dict,
        remember: Callable[[str, dict | None], Awaitable[None]] | None = None,
    ) -> dict | None:
        runtime = self.runtime()
        info = await runtime.get_info(name)
        before = evidence.get("process")
        bound = instance_id
        if not info and instance_id:
            # A retry after removal may find no name. A missing name alone
            # is insufficient if the SDK can still resolve the bound ID.
            if not before and not evidence.get("inactive"):
                return None
        if info:
            if instance_id and info.id != instance_id:
                raise ValueError("Refusing to stop unrelated box")
            instance_id = info.id
            if info.state.pid:
                try:
                    observed = process_identity(info.state.pid)
                except (ProcessLookupError, FileNotFoundError):
                    observed = None
                if before and before != observed and still_running(before):
                    return None
                before = observed or before
            if info.state.status == "running":
                box = await runtime.get(info.id)
                if box is not None:
                    await box.stop()
                info = await runtime.get_info(instance_id)
            # BoxLite retains failed starts for diagnosis. The SDK only
            # permits non-forced removal of an inactive instance with no PID.
            if info and (
                info.id != instance_id
                or info.state.status not in {"stopped", "configured", "failed"}
                or info.state.pid is not None
            ):
                return None
        if before and still_running(before):
            return None
        self.handles.pop(name, None)
        if info and instance_id:
            # A worker can die between create/start and recording its handle.
            # Persist the identity before removal takes away the lookup by name.
            if remember and (not bound or before != evidence.get("process")):
                await remember(instance_id, before)
            await runtime.remove(instance_id, force=False)
        if await runtime.get_info(name) or (
            instance_id and await runtime.get_info(instance_id)
        ):
            return None
        return {
            "instance_id": instance_id,
            "process": before,
            "removed": True,
            "exited": True if before else None,
        }

    async def shutdown(self):
        # The SDK default belongs to the process. Its shutdown() permanently
        # disables creation. Stop guests in our dedicated home, retaining their
        # disks and bindings for replay. Only task settlement may remove them.
        if self._runtime is None:
            return
        try:
            async with AsyncExitStack() as stops:
                for info in await self._runtime.list_info():
                    if info.state.status == "running":
                        box = await self._runtime.get(info.id)
                        if box is not None:
                            stops.push_async_callback(box.stop)
        finally:
            self.handles.clear()
            self._runtime = None
