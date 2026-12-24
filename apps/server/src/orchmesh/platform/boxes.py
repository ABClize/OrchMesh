"""Task workspace client. Only the local Unix-socket runner can call Docker."""

import asyncio
import json
import os
import re
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from pydantic_ai.workspaces import (
    CommandResult,
    Workspace,
    WorkspaceCommand,
    WorkspaceRef,
    WorkspaceTimeoutError,
    WorkspaceUnavailableError,
)

from ..config import Settings
from .tool_errors import PlatformToolError


class GuestExited(WorkspaceUnavailableError):
    """The runner positively identified the stopped instance."""


def image_path(settings: Settings) -> Path:
    root = settings.sandbox_image_dir or settings.data_dir / "images/current"
    if not (root / "runtime.json").is_file():
        raise PlatformToolError("SANDBOX_IMAGE", "请先构建本机 gVisor 沙盒镜像。")
    return root.resolve(strict=True)


def policy(settings: Settings) -> dict:
    if not os.getuid():
        raise PlatformToolError("SANDBOX_HOST", "请使用非 root 服务账号运行沙盒。")
    try:
        manifest = json.loads((image_path(settings) / "runtime.json").read_text())
        image = manifest["image"]
        engine = manifest["engine"]
        if not re.fullmatch("sha256:[0-9a-f]{64}", image) or not engine:
            raise KeyError
    except (KeyError, TypeError, json.JSONDecodeError, OSError):
        raise PlatformToolError("SANDBOX_STORAGE", "请重新构建本机沙盒镜像。") from None
    return {
        "image": image,
        "engine": engine,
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


class Runner:
    """Use a private child in development and a managed socket in production."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.child: asyncio.subprocess.Process | None = None
        self.temp: tempfile.TemporaryDirectory | None = None
        self.lock = asyncio.Lock()

    async def address(self) -> Path:
        if self.settings.sandbox_socket:
            return self.settings.sandbox_socket
        async with self.lock:
            if self.child is None or self.child.returncode is not None:
                if self.temp:
                    self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory(dir="/tmp", prefix="om-runner-")
                socket = Path(self.temp.name) / "runner.sock"
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if k
                    in (
                        "PATH",
                        "HOME",
                        "DOCKER_HOST",
                        "DOCKER_CONFIG",
                        "DOCKER_CONTEXT",
                        "TMPDIR",
                        "DOCKER_TLS_VERIFY",
                        "DOCKER_CERT_PATH",
                        "XDG_RUNTIME_DIR",
                    )
                }
                child = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "orchmesh.platform.runner",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    env=env,
                )
                self.child = child
                assert child.stdin and child.stdout
                config = self.settings.model_dump(
                    mode="json",
                    include={
                        "sandbox_dependency_hosts",
                        "sandbox_memory_mib",
                        "public_dns_url",
                    },
                )
                config.update(
                    data_dir=str(self.settings.data_dir.resolve()),
                    sandbox_image_dir=str(
                        (
                            self.settings.sandbox_image_dir
                            or self.settings.data_dir / "images/current"
                        ).absolute()
                    ),
                    sandbox_socket=str(socket),
                )
                child.stdin.write(json.dumps(config).encode() + b"\n")
                try:
                    async with asyncio.timeout(20):
                        if await child.stdout.readline() != b"ready\n":
                            raise WorkspaceUnavailableError("Runner failed to start")
                except BaseException:
                    child.stdin.close()
                    raise
            assert self.temp
            return Path(self.temp.name) / "runner.sock"

    async def call(self, action: str, name: str, **args) -> dict:
        async with asyncio.timeout(360):
            reader, writer = await asyncio.open_unix_connection(
                await self.address(), limit=64 * 1024**2
            )
            try:
                writer.write(
                    json.dumps(
                        dict(action=action, name=name, **args), ensure_ascii=False
                    ).encode()
                    + b"\n"
                )
                await writer.drain()
                response = json.loads(await reader.readline())
            finally:
                writer.close()
                await writer.wait_closed()
        match response.get("error"):
            case "exited":
                raise GuestExited("Sandbox exited")
            case "timeout":
                raise WorkspaceTimeoutError("Sandbox command timed out")
            case "storage":
                raise PlatformToolError("SANDBOX_STORAGE", "请检查沙盒镜像和存储空间。")
            case None:
                return response
            case _:
                raise WorkspaceUnavailableError("Sandbox runner failed")

    async def close(self):
        if self.child and self.child.stdin:
            self.child.stdin.close()
            await self.child.wait()
            self.child = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None


@dataclass
class RemoteWorkspace:
    runner: Runner
    name: str
    process: dict

    @property
    def ref(self) -> WorkspaceRef:
        return WorkspaceRef(provider="docker", id=self.process["id"])

    async def working_dir(self) -> str:
        return "/workspace"

    async def run(
        self,
        command: WorkspaceCommand,
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        result = await self.runner.call(
            "run",
            self.name,
            process=self.process,
            command=command,
            shell=shell,
            env=dict(env or {}),
            timeout=timeout,
        )
        return CommandResult(**result)


class Boxes:
    def __init__(self, settings: Settings):
        self.data = settings.data_dir.resolve()
        self.runner = Runner(settings)
        self.handles: dict[str, Attached] = {}

    def check_home(self):
        if self.data != self.runner.settings.data_dir.resolve():
            raise RuntimeError("Sandbox data directory changed")

    async def acquire(
        self,
        name: str,
        instance_id: str | None,
        root: Path,
        config: dict,
        process: dict | None = None,
    ) -> Attached:
        self.check_home()
        if root != self.data / "grants" / name:
            raise ValueError("Invalid grant location")
        previous = process
        process = await self.runner.call(
            "open", name, instance=instance_id, config=config, process=previous
        )
        if instance_id and (process["id"] != instance_id or process != previous):
            raise ValueError("Sandbox identity changed")
        attached = Attached(
            process["id"],
            Workspace(RemoteWorkspace(self.runner, name, process)),
            process,
        )
        self.handles[name] = attached
        return attached

    async def stop(
        self,
        name: str,
        instance_id: str | None,
        evidence: dict,
        remember: Callable[[str, dict | None], Awaitable[None]] | None = None,
    ) -> dict | None:
        config = evidence.get("policy") or policy(self.runner.settings)
        process = evidence.get("process")
        if process and "engine" not in process:
            raise ValueError("Drain legacy bindings before upgrading")
        result = await self.runner.call(
            "halt", name, instance=instance_id, process=process, config=config
        )
        if result:
            instance_id = str(result["id"])
            process = result["process"]
            if remember and not evidence.get("inactive"):
                await remember(instance_id, process)
        elif instance_id and not evidence.get("inactive"):
            return None
        self.handles.pop(name, None)
        await self.runner.call("remove", name, instance=instance_id, config=config)
        return {
            "instance_id": instance_id,
            "process": process,
            "removed": True,
            "exited": True if process else None,
        }

    async def shutdown(self):
        try:
            # A missing guest must not cancel unrelated pause requests.
            results = await asyncio.gather(
                *(
                    self.runner.call("pause", name, process=handle.process)
                    for name, handle in self.handles.items()
                ),
                return_exceptions=True,
            )
            errors = [r for r in results if isinstance(r, BaseException)]
            if errors:
                raise BaseExceptionGroup("Sandbox pause failed", errors)
        finally:
            self.handles.clear()
            await self.runner.close()
