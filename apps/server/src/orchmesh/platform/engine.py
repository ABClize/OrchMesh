"""Only the local sandbox runner invokes Docker. No caller-provided Docker options."""

import asyncio
import hashlib
import json
import re
from pathlib import Path

from pydantic_ai.workspaces import WorkspaceRef
from pydantic_ai_harness.docker_container import DockerContainerBackend

from ..config import Settings

# Docker defaults tmpfs to noexec. Task builds and local packages need to run
# their binaries inside the sandbox, including from a temporary build tree.
TMPFS = {
    "/tmp": "rw,nosuid,nodev,mode=1777,size=2g,exec",
    "/workspace": "rw,nosuid,nodev,mode=1777,size=4g,exec",
    "/run/pydantic-ai": "rw,nosuid,nodev,mode=1777,size=1m,noexec",
}


class AttachedBackend(DockerContainerBackend):
    """Harness 0.83 starts stopped refs. Only Engine may start a fresh container."""

    async def _start(self) -> None:
        # The working-directory exec fails if the container has since exited.
        # Starting it again would silently replace the workspace tmpfs.
        return


class Missing(RuntimeError):
    """An exact negative lookup, as distinct from an unreachable daemon."""


async def docker(*args: str) -> str:
    child = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(60):
            out, err = await child.communicate()
    finally:
        if child.returncode is None:
            child.kill()
            await child.wait()
    if child.returncode:
        message = (
            err.decode(errors="replace")
            .strip()
            .removeprefix("Error response from daemon: ")
            .removeprefix("Error: ")
        )
        if message in {
            f"No such container: {args[-1]}",
            f"No such network: {args[-1]}",
            f"network {args[-1]} not found",
        }:
            raise Missing(message)
        raise RuntimeError(message[:500])
    return out.decode().strip()


def verify(info: dict, config: dict, root: Path, network: list[str]) -> None:
    host = info["HostConfig"]
    memory = config["memory"] * 1024**2
    expected = {
        "Runtime": "runsc",
        "Tmpfs": TMPFS,
        "Init": True,
        "IpcMode": "private",
        "NetworkMode": network[1],
        "Memory": memory,
        "MemorySwap": memory,
        "NanoCpus": 1_000_000_000,
        "PidsLimit": 128,
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
    }
    if (
        any(host.get(k) != v for k, v in expected.items())
        or any(
            host.get(k)
            for k in (
                "Privileged",
                "CapAdd",
                "Devices",
                "DeviceRequests",
                "PortBindings",
                "PublishAllPorts",
                "PidMode",
                "VolumesFrom",
            )
        )
        or host["LogConfig"]["Type"] != "none"
        or host["RestartPolicy"]["Name"] != "no"
        or info["Image"] != config["image"]
        or info["Config"]["Entrypoint"]
        or info["Config"]["Cmd"] != ["/bin/sleep", "infinity"]
        or info["Config"]["WorkingDir"] != "/workspace"
        or info["Config"]["User"] != f"{config['uid']}:{config['gid']}"
        or set(info["NetworkSettings"]["Networks"]) != {network[1]}
    ):
        raise ValueError("Unexpected sandbox policy")
    for flag, key in (
        ("--add-host", "ExtraHosts"),
        ("--dns", "Dns"),
        ("--dns-option", "DnsOptions"),
    ):
        if sorted(host.get(key) or []) != sorted(
            network[i + 1] for i, arg in enumerate(network) if arg == flag
        ):
            raise ValueError("Unexpected sandbox network")
    (mount,) = info["Mounts"]
    if (
        mount["Type"] != "bind"
        or mount["Source"] != str(root)
        or mount["RW"]
        or mount["Destination"] != "/mnt/grants"
    ):
        raise ValueError("Unexpected sandbox mount")


def grants(data: Path, name: str) -> Path:
    if not re.fullmatch(r"orch-[a-zA-Z0-9_-]{1,110}", name):
        raise ValueError("Invalid sandbox name")
    root = data / "grants" / name
    if (
        root.resolve() != root
        or {p.name for p in root.iterdir()} != {"inputs", "skills", "seed"}
        or any(p.is_symlink() or not p.is_dir() for p in root.iterdir())
    ):
        raise ValueError("Invalid grant tree")
    return root


OWNER = "io.orchmesh.owner"
POLICY = "io.orchmesh.policy"


def identity(info: dict, engine_id: str) -> dict:
    return {
        "engine": engine_id,
        "id": info["Id"],
        "started": info["State"]["StartedAt"],
    }


class Engine:
    """Names survive an interrupted create. All mutations after that use full IDs."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.data = settings.data_dir.resolve()
        self.owner = hashlib.sha256(str(self.data).encode()).hexdigest()
        self.sessions: dict[str, DockerContainerBackend] = {}

    async def inspect(self, key: str) -> dict | None:
        try:
            (info,) = json.loads(await docker("container", "inspect", key))
        except Missing:
            return None
        if (info["Config"]["Labels"] or {}).get(OWNER) != self.owner or key not in (
            info["Name"][1:],
            info["Id"],
        ):
            raise ValueError("Refusing to manage unrelated container")
        return info

    async def open(
        self, name: str, instance: str | None, config: dict, process: dict | None
    ) -> dict:
        root = grants(self.data, name)
        info = await self.inspect(name)
        if instance and (not info or info["Id"] != instance):
            raise ValueError("Original sandbox missing")
        if info and instance and process != identity(info, config["engine"]):
            raise ValueError("Unexpected sandbox restart")
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        if info and info["Config"]["Labels"].get(POLICY) != digest:
            raise ValueError("Sandbox policy changed")
        if info and instance and info["State"]["Status"] == "exited":
            if info["State"]["Pid"] or info["State"]["Running"]:
                raise ValueError("Exit has not been confirmed")
            return {"error": "exited"}
        network = ["--network", "none"]
        if config["hosts"]:
            from . import egress

            network = await egress.provision(
                name,
                config["image"],
                config["hosts"],
                self.owner,
                settings=self.settings,
            )
        if info is None:
            if "," in str(root):
                raise ValueError("Unsupported path")
            opts = [
                "--runtime",
                "runsc",
                "--pull",
                "never",
                "--name",
                name,
                "--init",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--user",
                f"{config['uid']}:{config['gid']}",
                "--cpus",
                "1",
                "--pids-limit",
                "128",
                "--memory",
                f"{config['memory']}m",
                "--memory-swap",
                f"{config['memory']}m",
                "--label",
                f"{OWNER}={self.owner}",
                "--label",
                f"{POLICY}={digest}",
                "--label",
                "ai.pydantic.workspace=true",
                "--log-driver",
                "none",
                "--mount",
                f"type=bind,src={root},dst=/mnt/grants,readonly,bind-recursive=disabled",
            ]
            for path, options in TMPFS.items():
                opts += ["--tmpfs", f"{path}:{options}"]
            for key in (
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "NO_PROXY",
                "ALL_PROXY",
                "FTP_PROXY",
            ):
                opts += ["--env", key + "=", "--env", key.lower() + "="]
            cid = await docker("create", *opts, *network, config["image"])
            info = await self.inspect(cid)
        if not info or info["Config"]["Labels"].get(POLICY) != digest:
            raise ValueError("Sandbox policy changed")
        cid = info["Id"]
        state = info["State"]
        if state["Status"] == "created" and instance is None:
            verify(info, config, root, network)
            await docker("start", cid)
        elif state["Paused"]:
            verify(info, config, root, network)
            await docker("unpause", cid)
        elif state["Status"] != "running":
            raise ValueError("Stopped workspace cannot be restarted")
        info = await self.inspect(cid)
        if (
            not info
            or info["State"]["Status"] != "running"
            or info["Name"] != "/" + name
        ):
            raise ValueError("Sandbox did not start")
        verify(info, config, root, network)
        current = identity(info, config["engine"])
        if instance and current != process:
            raise ValueError("Unexpected sandbox restart")
        if cid not in self.sessions:
            if "gvisor" not in await docker("exec", cid, "uname", "-r"):
                raise ValueError("Expected gVisor")
            backend = AttachedBackend(ref=WorkspaceRef(provider="docker", id=cid))
            if await backend.working_dir() != "/workspace":
                raise ValueError("Unexpected working directory")
            live = await self.inspect(cid)
            if (
                not live
                or live["State"]["Status"] != "running"
                or current != identity(live, config["engine"])
            ):
                raise ValueError("Sandbox changed during attach")
            self.sessions[cid] = backend
        return current

    async def halt(
        self, name: str, instance: str | None, process: dict | None
    ) -> dict | None:
        info = await self.inspect(name)
        if not info:
            if instance and await self.inspect(instance):
                raise ValueError("Original sandbox is still registered")
            return None
        cid = info["Id"]
        if instance and instance != cid:
            raise ValueError("Refusing to stop unrelated container")
        self.sessions.pop(cid, None)
        state = info["State"]
        if process and process["started"] != state["StartedAt"]:
            raise ValueError("Unexpected sandbox restart")
        if state["Running"]:
            await docker("kill", cid)
            info = await self.inspect(cid)
        if (
            not info
            or info["State"]["Status"] not in {"exited", "created"}
            or info["State"]["Pid"]
        ):
            raise ValueError("Exit has not been confirmed")
        return info

    async def remove(self, name: str, instance: str | None, hosts: list[str]) -> None:
        if instance and (info := await self.inspect(instance)):
            if (
                info["Name"] != "/" + name
                or info["State"]["Running"]
                or info["State"]["Pid"]
                or info["State"]["Status"] not in {"exited", "created"}
            ):
                raise ValueError("Refusing to remove active sandbox")
            await docker("rm", instance)
        if await self.inspect(name) or (instance and await self.inspect(instance)):
            raise ValueError("Sandbox still registered")
        if hosts:
            from . import egress

            await egress.cleanup(name, self.owner)
