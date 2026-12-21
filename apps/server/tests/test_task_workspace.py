"""VM-independent tests for file delivery and database/VM boundaries."""

import hashlib
import uuid
from contextlib import aclosing, asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from pydantic import ValidationError
from pydantic_ai.workspaces import CommandResult, Workspace
from scenarios import admit, configure, start
from toolkit import invoke

from orchmesh.platform import artifacts, boxes
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.operations import local_receipt
from orchmesh.platform.sandboxes import stage
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Artifact, SandboxBinding, Task


@pytest.mark.parametrize("outcome", ["succeeded", "failed"])
async def test_only_successful_receipts_become_authorized_artifacts(
    app, monkeypatch, outcome
):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as user,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        owner, cid, tid = await admit(manager, user)
        token = await start(manager, tid)
        file = b"delivered"
        monkeypatch.setattr(artifacts, "read_guest", AsyncMock(return_value=file))
        args = {"files": [{"path": "dir/report.txt"}]}
        result = await artifacts.capture(
            manager.settings.data_dir, None, tid, "show", **args
        )
        [item] = result["files"]
        assert item["digest"] == hashlib.sha256(file).hexdigest()
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            session.add(local_receipt(task, "show", "present", args, result))
            # Model/MCP text that resembles a file result cannot forge a download.
            spoof = {**item, "id": str(uuid.uuid4())}
            session.add(
                local_receipt(
                    task,
                    "fake",
                    "mcp__fake__present",
                    {},
                    {"kind": result["kind"], "files": [spoof]},
                )
            )

        async def download(client):
            return await client.get(
                "/api/workspace/file", params={"path": item["path"]}
            )

        assert (await download(user)).status_code == 404
        async with manager.db.sessions.begin() as session:
            await finish(session, manager, token, outcome, {"summary": "x"})
        assert (await download(other)).status_code == 404
        response = await download(user)
        if outcome == "succeeded":
            assert response.content == file
        else:
            assert response.status_code == 404
        next_task = await manager.admit(owner, cid, "now", "next")
        async with manager.db.sessions() as session:
            assert not await session.get(Artifact, spoof["id"])
            grants = (await session.get(Task, next_task)).inputs.execution_spec[
                "grants"
            ]
            assert [g["id"] for g in grants] == (
                [item["id"]] if outcome == "succeeded" else []
            )


def test_input_staging_is_repeatable_and_verifies_id_path_and_digest(tmp_path):
    source = tmp_path / "input"
    source.write_bytes(b"approved")
    root = tmp_path / "task"
    grant = {
        "name": "doc",
        "id": "id-1",
        "digest": hashlib.sha256(b"approved").hexdigest(),
    }
    for _ in range(2):
        stage(root, [], [(grant, source)], None, 0)
    target = root / "inputs/id-1/doc"
    assert target.read_bytes() == b"approved"
    for bad in [
        {"name": "../escape"},
        {"name": "wrong/dir"},
        {"id": "../other"},
        {"digest": "wrong"},
    ]:
        with pytest.raises(ValueError):
            stage(root, [], [({**grant, **bad}, source)], None, 0)
    target.unlink()
    target.symlink_to(source)
    with pytest.raises(ValueError):
        stage(root, [], [(grant, source)], None, 0)


@pytest.mark.parametrize(
    "name,args",
    [
        ("write", {"path": "/tmp/f", "content": "bad"}),
        ("read", {"path": "../other"}),
        ("edit", {"path": "/skills/example", "old_text": "before", "new_text": ""}),
        ("glob", {"path": "/etc", "pattern": "*"}),
        ("grep", {"path": "/inputs/../untrusted", "pattern": "test"}),
        ("present", {"files": [{"path": "ok"}, {"path": "/inputs/ungranted"}]}),
    ],
)
async def test_invalid_paths_do_not_start_a_vm(app, monkeypatch, name, args):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        open_box = AsyncMock()
        monkeypatch.setattr(manager.sandboxes, "open", open_box)
        with pytest.raises(PlatformToolError, match="INVALID_FILE_REQUEST"):
            await invoke(manager, token, name, args, "invalid")
        open_box.assert_not_called()


async def test_malformed_file_arguments_cannot_open_a_workspace(app, monkeypatch):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        workspace = Mock(side_effect=AssertionError("unexpected VM request"))
        monkeypatch.setattr(manager.sandboxes, "workspace", workspace)
        for name, args in [
            ("read", {"path": "file", "offset": True}),
            ("read", {"path": "file", "limit": "1"}),
            ("glob", {"pattern": "*", "owner": "other"}),
            ("grep", {"pattern": "x", "include_glob": ["*.md"]}),
            ("write", {"path": "f", "content": "a", "key": "spoof"}),
            ("edit", {"path": "f", "old_text": "", "new_text": "a"}),
            ("run_command", {"command": "ls", "timeout": 1.0}),
            ("run_command", {"command": "ls", "timeout": 301}),
            ("present", {"files": [{"path": "f", "id": "spoof"}]}),
            ("present", {"request": {"files": [{"path": "f"}]}}),
        ]:
            with pytest.raises(ValidationError):
                await invoke(manager, token, name, args)
        workspace.assert_not_called()


async def test_replay_reuses_command_receipt_and_refuses_a_different_tool(
    app, monkeypatch
):
    manager = configure(app)
    guest = Mock(spec=Workspace)
    guest.run.return_value = CommandResult(exit_code=0, stdout="done", stderr="")

    @asynccontextmanager
    async def workspace(token):
        yield guest

    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        args = {"command": "python3 report.py"}
        monkeypatch.setattr(manager.sandboxes, "workspace", workspace)
        first = await invoke(manager, token, "run_command", args, "one")
        assert first["stdout"] == "done"
        monkeypatch.setattr(
            manager.sandboxes, "workspace", Mock(side_effect=AssertionError("new VM"))
        )
        again = await invoke(
            manager, token, "run_command", {**args, "timeout": 120}, "one"
        )
        assert again == first
        with pytest.raises(PlatformToolError, match="INVALID_FILE_REQUEST"):
            await invoke(manager, token, "read", {"path": "report.py"}, "one")


@pytest.mark.parametrize("ok", [False, True])
async def test_checkpoint_candidate_is_recorded_before_removal_and_only_once(
    app, monkeypatch, ok
):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        sandboxes = manager.sandboxes
        monkeypatch.setattr(boxes, "policy", lambda settings: {})
        binding = await sandboxes.reserve(token)
        assert (await sandboxes.reserve(token)).creation_key == binding.creation_key
        pk = (tid, token.epoch)
        async with manager.db.sessions.begin() as session:
            row = await session.get(SandboxBinding, pk)
            row.instance_id = "box"
            row.checkpoint_ref = "a" * 64
        snapshot = AsyncMock(
            return_value={"candidate": "b" * 64},
            side_effect=None if ok else ValueError("bad archive"),
        )
        remove = AsyncMock(side_effect=[None, {"status": "gone"}])
        monkeypatch.setattr(sandboxes, "snapshot", snapshot)
        monkeypatch.setattr(sandboxes.boxes, "stop", remove)
        assert await sandboxes.release(tid, token, save=True) is None
        async with manager.db.sessions() as session:
            row = await session.get(SandboxBinding, pk)
            assert row.evidence["closing"] and not row.released_at
            assert row.checkpoint_ref == "a" * 64
        for _ in range(2):
            state = await sandboxes.release(tid, token, save=True)
            assert state["checkpoint"] == ("b" if ok else "a") * 64
            assert bool(state.get("workspace_error")) != ok
        snapshot.assert_awaited_once()
        assert remove.await_count == 2
        async with manager.db.sessions() as session:
            row = await session.get(SandboxBinding, pk)
            assert row.released_at and row.evidence["stop"] == {"status": "gone"}


async def test_capacity_survives_worker_replacement_and_requires_confirmed_exit(
    app, monkeypatch
):
    import asyncio

    from orchmesh.platform import sandboxes as sandbox_api
    from orchmesh.platform.sandboxes import Sandboxes

    manager = configure(app)
    monkeypatch.setattr(boxes, "policy", lambda _: {})
    manager.settings.max_active_sandboxes = 1
    async with aclosing(await authenticated(app)) as client:
        _, _, one = await admit(manager, client, request_id="sandbox-one")
        _, _, two = await admit(manager, client, request_id="sandbox-two")
        a, b = await start(manager, one), await start(manager, two)
        active = await manager.sandboxes.reserve(a)
        new = Sandboxes(manager)
        assert (await new.reserve(a)).creation_key == active.creation_key
        monkeypatch.setattr(
            new.boxes, "stop", AsyncMock(side_effect=[None, {"removed": True}])
        )
        assert await new.release(one, a) is None
        with monkeypatch.context() as patch:
            patch.setattr(sandbox_api, "CAPACITY_WAIT_SECONDS", 0.02)
            with pytest.raises(PlatformToolError, match="SANDBOX_BUSY"):
                await new.reserve(b)
        async with manager.db.sessions() as session:
            assert not await session.get(SandboxBinding, (two, b.epoch))
        blocked = asyncio.Event()
        wait = new.capacity.wait

        async def track_wait():
            blocked.set()
            return await wait()

        monkeypatch.setattr(new.capacity, "wait", track_wait)
        waiting = asyncio.create_task(new.reserve(b))
        await asyncio.wait_for(blocked.wait(), timeout=2)
        assert not waiting.done()
        assert await new.release(one, a) == {}
        assert (await asyncio.wait_for(waiting, timeout=1)).task_id == two
