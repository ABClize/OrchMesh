"""The runner must reject an unexpected runtime or host access on takeover."""

import pytest

from orchmesh.platform.engine import TMPFS, verify

IMAGE = "sha256:" + "1" * 64
CONFIG = {"image": IMAGE, "memory": 512, "uid": 501, "gid": 20, "hosts": []}


def test_takeover_checks_runtime_limits_and_mounts(tmp_path):
    host = {
        "Runtime": "runsc",
        "Tmpfs": TMPFS,
        "Init": True,
        "IpcMode": "private",
        "LogConfig": {"Type": "none"},
        "Memory": 536870912,
        "MemorySwap": 536870912,
        "NanoCpus": 1000000000,
        "PidsLimit": 128,
        "NetworkMode": "none",
        "ReadonlyRootfs": True,
        "CapDrop": ["ALL"],
        "SecurityOpt": ["no-new-privileges"],
        "RestartPolicy": {"Name": "no"},
    }
    mount = {
        "Type": "bind",
        "Source": str(tmp_path),
        "RW": False,
        "Destination": "/mnt/grants",
    }
    info = {
        "Image": IMAGE,
        "HostConfig": host,
        "Config": {
            "User": "501:20",
            "Entrypoint": None,
            "Cmd": ["/bin/sleep", "infinity"],
            "WorkingDir": "/workspace",
        },
        "Mounts": [mount],
        "NetworkSettings": {"Networks": {"none": {}}},
    }
    verify(info, CONFIG, tmp_path, ["--network", "none"])
    for key, value in [
        ("Runtime", "runc"),
        ("Tmpfs", {}),
        ("Init", False),
        ("IpcMode", "host"),
        ("Memory", 0),
        ("NanoCpus", 0),
        ("PidsLimit", 0),
        ("NetworkMode", "host"),
        ("Privileged", True),
        ("ReadonlyRootfs", False),
        ("CapAdd", ["SYS_ADMIN"]),
        ("PortBindings", {"80/tcp": []}),
    ]:
        with pytest.raises(ValueError):
            verify(
                {**info, "HostConfig": {**host, key: value}},
                CONFIG,
                tmp_path,
                ["--network", "none"],
            )
    for key, value in [("Source", "/"), ("RW", True)]:
        with pytest.raises(ValueError):
            verify(
                {**info, "Mounts": [{**mount, key: value}]},
                CONFIG,
                tmp_path,
                ["--network", "none"],
            )


async def test_foreign_container_is_never_stopped(tmp_path, monkeypatch):
    import json
    from unittest.mock import AsyncMock

    from orchmesh.config import Settings
    from orchmesh.platform import engine

    fake = AsyncMock(
        return_value=json.dumps(
            [{"Name": "/orch-test", "Id": "a" * 64, "Config": {"Labels": {}}}]
        )
    )
    monkeypatch.setattr(engine, "docker", fake)
    runner = engine.Engine(Settings(_env_file=None, data_dir=tmp_path))
    with pytest.raises(ValueError, match="unrelated"):
        await runner.halt("orch-test", None, None)
    fake.assert_awaited_once_with("container", "inspect", "orch-test")


async def test_restarted_sandbox_cannot_resume_a_task(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from orchmesh.config import Settings
    from orchmesh.platform import engine

    name, cid = "orch-test", "a" * 64
    for leaf in ("inputs", "seed", "skills"):
        (tmp_path / "grants" / name / leaf).mkdir(parents=True)
    runner = engine.Engine(Settings(_env_file=None, data_dir=tmp_path))
    previous = {"id": cid, "started": "first", "engine": "one"}
    info = {"Id": cid, "State": {"StartedAt": "second"}}
    monkeypatch.setattr(runner, "inspect", AsyncMock(return_value=info))
    cli = AsyncMock()
    monkeypatch.setattr(engine, "docker", cli)
    with pytest.raises(ValueError, match="restart"):
        await runner.open(name, cid, {**CONFIG, "engine": "one"}, previous)
    cli.assert_not_called()


async def test_attach_never_restarts_a_dead_tmpfs_container(monkeypatch):
    from unittest.mock import AsyncMock

    from pydantic_ai.workspaces import CommandResult, WorkspaceRef

    from orchmesh.platform import engine

    monkeypatch.setattr("shutil.which", lambda name: "/bin/docker")
    backend = engine.AttachedBackend(ref=WorkspaceRef(provider="docker", id="a" * 64))
    execute = AsyncMock(
        return_value=CommandResult(stdout="", stderr="gone", exit_code=1)
    )
    monkeypatch.setattr(backend._runner, "run", execute)
    from pydantic_ai.workspaces import WorkspaceError

    with pytest.raises(WorkspaceError):
        await backend.working_dir()
    assert [call.args[0][1] for call in execute.await_args_list] == ["exec"]
