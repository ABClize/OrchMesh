"""Task-scoped disposable containers, accessed through official DSH SSH providers."""

import asyncio
import hashlib
import json
import os
import shlex
import signal
from pathlib import Path

from .. import workspace_access
from ..config import Settings
from ..workspace import MAX_FILE


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


async def command(*args: str, timeout: float = 30) -> str:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        async with asyncio.timeout(timeout):
            output, _ = await process.communicate()
    except BaseException:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        await process.wait()
        raise
    if process.returncode:
        raise RuntimeError(f"Sandbox command failed: {args[0]}")
    return output.decode().strip()


class Sandboxes:
    def __init__(self, settings: Settings):
        self.settings = settings

    def root(self, task_id: str) -> Path:
        return self.settings.data_dir / "tasks" / task_id

    def name(self, task_id: str) -> str:
        return f"orchmesh-task-{task_id}"

    async def start(
        self,
        task_id: str,
        *,
        inputs: list[tuple[Path, str]] | None = None,
    ) -> tuple[dict, dict]:
        root = self.root(task_id)
        root.mkdir(parents=True, exist_ok=True)
        skills = root / "skills"
        skills.mkdir(exist_ok=True)
        keys = root / "ssh"
        keys.mkdir(exist_ok=True, mode=0o700)
        if not (keys / "identity").exists():
            await command(
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-f",
                str(keys / "identity"),
            )
        name = self.name(task_id)
        modules = self.settings.runtime_dir / "node_modules"
        found = await command(
            "docker", "ps", "-a", "--filter", f"name=^{name}$", "--format", "{{.Names}}"
        )
        initializing = root / ".workspace-initializing"
        if not found:
            # This trusted marker is cleared before exposing SSH providers.
            # A crash during input staging can therefore finish staging on
            # recovery, without ever copying as root into an agent's paths.
            initializing.touch(mode=0o600)
            sync_directory(root)
            args = [
                "docker",
                "run",
                "-d",
                "--name",
                name,
                "--label",
                "orchmesh.task=true",
                "--publish",
                "127.0.0.1::22",
                "--pids-limit",
                "256",
                "--memory",
                "1g",
                "--mount",
                f"type=bind,src={skills},dst=/skills,readonly",
                "--mount",
                f"type=bind,src={modules},dst=/opt/orchmesh/node_modules,readonly",
                "--mount",
                f"type=bind,src={keys / 'identity.pub'},"
                "dst=/home/node/.ssh/authorized_keys,readonly",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev",
            ]
            for rg in modules.glob("@vscode/ripgrep-*/bin/rg"):
                args += ["--mount", f"type=bind,src={rg},dst={rg},readonly"]
            await command(*args, self.settings.dsh_image)
        else:
            mounts = json.loads(
                await command("docker", "inspect", name, "--format", "{{json .Mounts}}")
            )
            if any(mount["Destination"] == "/workspace" for mount in mounts):
                raise RuntimeError(
                    "Task container has a retired /workspace mount; start a new task"
                )
            await command("docker", "start", name)
        if initializing.exists():
            # Only a fresh, not-yet-exposed workspace receives inputs. Never
            # docker-cp as root into paths a running agent could have replaced.
            for source, relative in inputs or []:
                parts = Path(relative).parts
                if (
                    len(parts) != 3
                    or parts[0] != "inputs"
                    or any(p in (".", "..") or "\\" in p for p in parts)
                ):
                    raise ValueError("Invalid task input path")
                parent = "/workspace/" + "/".join(parts[:-1])
                await command(
                    "docker", "exec", "--user", "node", name, "mkdir", "-p", parent
                )
                await command(
                    "docker", "cp", str(source), f"{name}:/workspace/{relative}"
                )
                await command(
                    "docker",
                    "exec",
                    name,
                    "chown",
                    "node:node",
                    f"/workspace/{relative}",
                )
            initializing.unlink()
            sync_directory(root)
        port = (await command("docker", "port", name, "22")).split(":")[-1]
        # Obtain the host key from the trusted local container, not an
        # unauthenticated scan.
        public = await command(
            "docker", "exec", name, "cat", "/etc/ssh/ssh_host_ed25519_key.pub"
        )
        (keys / "known_hosts").write_text(f"[127.0.0.1]:{port} {public}\n")
        configuration = keys / "config"
        configuration.write_text(
            f"Host task\n HostName 127.0.0.1\n Port {port}\n User node\n"
            f" IdentityFile {keys / 'identity'}\n IdentitiesOnly yes\n"
            f" UserKnownHostsFile {keys / 'known_hosts'}\n"
            " StrictHostKeyChecking yes\n ConnectTimeout 10\n"
        )
        binary = keys / "bin"
        binary.mkdir(exist_ok=True)
        wrapper = binary / "ssh"
        wrapper.write_text(
            f'#!/bin/sh\nexec /usr/bin/ssh -F {shlex.quote(str(configuration))} "$@"\n'
        )
        wrapper.chmod(0o700)
        for attempt in range(30):
            try:
                await command(str(wrapper), "task", "true")
                break
            except RuntimeError:
                if attempt == 29:
                    raise
                await asyncio.sleep(0.1)
        helper = modules / "@deepseek-ai/dsh-ssh/lib/helper.js"
        return (
            {
                "helper": (
                    "/opt/orchmesh/node_modules/@deepseek-ai/dsh-ssh/lib/helper.js"
                ),
                "hash": hashlib.sha256(helper.read_bytes()).hexdigest(),
            },
            {"PATH": str(binary) + os.pathsep + os.environ["PATH"]},
        )

    async def read_file(self, task_id: str, relative: str) -> bytes:
        return await self._snapshot(task_id, "file", relative, MAX_FILE)

    async def read_directory(self, task_id: str, relative: str, limit: int) -> bytes:
        return await self._snapshot(task_id, "tree", relative, limit)

    async def _snapshot(
        self, task_id: str, kind: str, relative: str, limit: int
    ) -> bytes:
        process = await asyncio.create_subprocess_exec(
            "docker",
            "exec",
            "--user",
            "node",
            self.name(task_id),
            "python3",
            "-I",
            "-c",
            Path(workspace_access.__file__).read_text(),
            kind,
            relative,
            str(limit),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        output = bytearray()
        # ZIP_STORED tree snapshots have bounded entry/name overhead in addition
        # to their bounded uncompressed payload. No arbitrary tree is copied out.
        maximum = limit + (10 * 1024 * 1024 if kind == "tree" else 0)
        try:
            async with asyncio.timeout(30):
                assert process.stdout is not None
                while chunk := await process.stdout.read(65536):
                    output.extend(chunk)
                    if len(output) > maximum:
                        raise ValueError("Workspace export exceeds size limit")
                if await process.wait():
                    raise ValueError(
                        "Workspace export failed; check path, file type and size"
                    )
            return bytes(output)
        finally:
            if process.returncode is None:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()

    async def release(self, task_id: str) -> None:
        name = self.name(task_id)
        found = await command(
            "docker", "ps", "-a", "--filter", f"name=^{name}$", "--format", "{{.Names}}"
        )
        if found:
            await command("docker", "rm", "-f", name, timeout=10)
