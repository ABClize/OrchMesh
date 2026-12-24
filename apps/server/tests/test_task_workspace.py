"""VM-independent tests for file delivery and database/VM boundaries."""

import errno
import hashlib
import io
import stat
import uuid
import zipfile
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from pydantic import ValidationError
from pydantic_ai import CallDeferred
from pydantic_ai.workspaces import CommandResult, Workspace, WorkspaceTimeoutError
from scenarios import admit, configure, start
from sqlalchemy import event, select
from test_sandbox_boundary import archive
from toolkit import invoke

from orchmesh.platform import artifacts, boxes, workfiles, workspace_tools
from orchmesh.platform.coordination import NoLongerActive
from orchmesh.platform.lifecycle import finish, stop
from orchmesh.platform.operations import OperationConflict, local_receipt
from orchmesh.platform.sandboxes import stage
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Artifact, Operation, SandboxBinding, Task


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


async def test_disappearance_without_confirmed_exit_does_not_release(tmp_path):
    box = boxes.Boxes(Mock(data_dir=tmp_path))
    box.runner.call = AsyncMock(return_value={})
    evidence = {"policy": {"engine": "one"}, "process": {"engine": "one", "id": "disk"}}
    assert await box.stop("orch-name", "disk", evidence) is None
    assert box.runner.call.await_count == 1
    evidence["inactive"] = True
    proof = await box.stop("orch-name", "disk", evidence)
    assert proof and proof["removed"] and proof["exited"]


async def test_stop_recovers_disk_created_before_the_worker_could_bind_it(
    app, monkeypatch
):
    manager = configure(app)
    sandbox = manager.sandboxes
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        monkeypatch.setattr(boxes, "policy", lambda _: {"engine": "one"})
        await sandbox.reserve(token)
        calls = AsyncMock(
            side_effect=[
                {"id": "disk", "process": None},
                RuntimeError("lost remove response"),
                {},
                {},
            ]
        )
        monkeypatch.setattr(sandbox.boxes.runner, "call", calls)
        with pytest.raises(RuntimeError, match="lost remove"):
            await sandbox.release(tid, token)
        async with manager.db.sessions() as session:
            row = await session.get(SandboxBinding, (tid, token.epoch))
            assert not row.released_at and row.instance_id == "disk"
            assert row.evidence["inactive"] and row.evidence["closing"]
        assert await sandbox.release(tid, token) == {}
        assert [call.args[0] for call in calls.await_args_list] == [
            "halt",
            "remove",
            "halt",
            "remove",
        ]
        assert calls.await_args_list[-1].kwargs["instance"] == "disk"


@pytest.mark.parametrize(
    "extra", ["inputs/old/doc", "skills/old/secret", "seed/workspace.zip"]
)
async def test_takeover_rejects_unrecorded_grants_before_boot(app, monkeypatch, extra):
    manager = configure(app)
    sandbox = manager.sandboxes
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        monkeypatch.setattr(boxes, "policy", lambda _: {})
        binding = await sandbox.reserve(token)
        # Interrupted after installing an input, before committing its binding.
        orphan = sandbox.data / "grants" / binding.creation_key / extra
        orphan.parent.mkdir(parents=True)
        orphan.write_text("no current grant")
        async with manager.db.sessions.begin() as session:
            row = await session.get(SandboxBinding, (tid, token.epoch))
            row.instance_id = "box"
        acquire = AsyncMock(
            return_value=boxes.Attached("box", Mock(spec=Workspace), {})
        )
        monkeypatch.setattr(sandbox.boxes, "acquire", acquire)
        with pytest.raises(PlatformToolError, match="WORKSPACE_UNAVAILABLE"):
            async with sandbox.workspace(token):
                pytest.fail("stale input mounted")
        acquire.assert_not_called()
        # A recovered turn can go straight to archiving without another tool.
        monkeypatch.setattr(
            sandbox.boxes, "stop", AsyncMock(return_value={"removed": True})
        )
        state = await sandbox.release(tid, token, save=True)
        assert state == {"workspace_error": True}
        acquire.assert_not_called()


def test_staged_skill_is_immutable_across_takeover(tmp_path):
    skills = [("example", {"scripts/entry.py": "eA=="})]
    for _ in range(2):
        stage(tmp_path, skills, [], None, 0)
    script = tmp_path / "skills/example/scripts/entry.py"
    assert script.read_bytes() == b"x"
    script.write_bytes(b"changed")
    with pytest.raises(ValueError):
        stage(tmp_path, skills, [], None, 0)
    script.unlink()
    target = tmp_path / "other"
    target.write_bytes(b"private")
    script.symlink_to(target)
    with pytest.raises(ValueError):
        stage(tmp_path, skills, [], None, 0)
    assert target.read_bytes() == b"private"


@pytest.mark.parametrize("names", [("report", "report/day"), ("report/day", "report")])
def test_checkpoint_must_be_restorable_before_it_replaces_the_seed(tmp_path, names):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name in (*names, "report-other"):
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(entry, b"data")
    with pytest.raises(ValueError):
        workfiles.checkpoint(tmp_path, data.getvalue(), 1024)
    assert not list(tmp_path.glob("checkpoints/*"))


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
        with pytest.raises(PlatformToolError, match="INVALID_COMMAND"):
            await invoke(manager, token, "run_command", {"command": "ls\0"})
        workspace.assert_not_called()
        async with manager.db.sessions() as session:
            assert await session.scalar(select(Operation)) is None


@pytest.fixture
async def workspace_call(app, monkeypatch):
    manager = configure(app)
    guest = Mock(spec=Workspace)
    guest.backend = object()
    guest.run.return_value = CommandResult(exit_code=0, stdout="done", stderr="")

    monkeypatch.setattr(boxes, "policy", lambda _: {})
    monkeypatch.setattr(
        manager.sandboxes.boxes,
        "acquire",
        AsyncMock(return_value=boxes.Attached("box", guest, {})),
    )
    monkeypatch.setattr(workfiles, "pack", AsyncMock(return_value=(archive("file"), 0)))

    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        yield manager, token, guest


async def test_replay_requires_the_whole_command_and_tool(workspace_call, monkeypatch):
    manager, token, guest = workspace_call
    args = {"command": "python3 report.py"}
    guest.run.return_value = CommandResult(
        exit_code=7, stdout="a\0b", stderr="x" * 17000
    )
    first = await invoke(manager, token, "run_command", args, "one")
    assert first["exit_code"] == 7 and "不要自动重跑" in first["message"]
    assert first["stdout"] == "a␀b" and first["nul_escaped"]
    assert first["truncated"] and len(first["stderr"]) == 16000
    monkeypatch.setattr(
        manager.sandboxes, "workspace", Mock(side_effect=AssertionError("new VM"))
    )
    assert await invoke(manager, token, "run_command", args, "one") == first
    with pytest.raises(OperationConflict):
        await invoke(manager, token, "run_command", {**args, "timeout": 120}, "one")
    with pytest.raises(OperationConflict):
        await invoke(manager, token, "read", {"path": "report.py"}, "one")


@pytest.mark.parametrize(
    "tool,fields",
    [("write", {"content": "b"}), ("edit", {"old_text": "a", "new_text": "b"})],
)
async def test_file_version_is_part_of_replay(
    workspace_call, monkeypatch, tool, fields
):
    manager, token, guest = workspace_call
    helper = AsyncMock()
    method = getattr(helper, tool + "_file")
    method.return_value = "written"
    monkeypatch.setattr(workspace_tools, "_filesystem", lambda: helper)
    args = {"path": "file", "expected_hash": "v1", **fields}
    for path in ("/workspace/file", "./file"):
        assert await invoke(manager, token, tool, {**args, "path": path}) == "written"
    with pytest.raises(OperationConflict):
        await invoke(manager, token, tool, {**args, "expected_hash": "v2"})
    method.assert_awaited_once_with(workspace=guest.backend, **args)


async def test_guarded_write_cannot_recreate_a_missing_target(
    workspace_call, monkeypatch
):
    manager, token, guest = workspace_call
    guest.exists.return_value = False
    helper = AsyncMock()
    monkeypatch.setattr(workspace_tools, "_filesystem", lambda: helper)
    args = {"path": "missing/a", "content": "b", "expected_hash": "v1"}
    rejected = await invoke(manager, token, "write", args)
    assert rejected["error"] == "INVALID_EDIT"
    guest.exists.return_value = True
    assert await invoke(manager, token, "write", args) == rejected
    helper.create_directory.assert_not_called()
    helper.write_file.assert_not_called()


@pytest.mark.parametrize("failure", ["command", "save"])
async def test_interrupted_effect_blocks_replay_and_new_writes(
    workspace_call, failure, monkeypatch
):
    manager, token, guest = workspace_call
    if failure == "command":
        guest.run.side_effect = WorkspaceTimeoutError("interrupted")
    else:
        monkeypatch.setattr(
            workfiles, "install_blob", Mock(side_effect=OSError("disk full"))
        )
    args = {"command": "echo once >> count"}
    deferred = set()
    for _ in range(2):
        with pytest.raises(CallDeferred) as interrupted:
            await invoke(manager, token, "run_command", args, "one")
        assert interrupted.value.metadata is not None
        deferred.add(interrupted.value.metadata["operation_id"])
    blocked = await invoke(
        manager, token, "write", {"path": "f", "content": "x"}, "two"
    )
    assert blocked["error"] == "PENDING_OPERATION"
    guest.run.assert_awaited_once()
    async with manager.db.sessions() as session:
        (op,) = await session.scalars(select(Operation))
        assert op.receipt is None and deferred == {op.operation_id}


async def test_receipt_rollback_keeps_the_previous_workspace(
    workspace_call, monkeypatch
):
    manager, token, guest = workspace_call
    await invoke(manager, token, "run_command", {"command": "save"}, "first")
    async with manager.db.sessions() as session:
        binding = await session.get(SandboxBinding, (token.task_id, token.epoch))
        previous = binding.evidence["draft"]

    def interrupt(mapper, connection, operation):
        assert operation.receipt
        raise RuntimeError("receipt unavailable")

    monkeypatch.setattr(workfiles, "pack", AsyncMock(return_value=(archive("next"), 0)))
    args = {"command": "append"}
    event.listen(Operation, "after_update", interrupt)
    try:
        with pytest.raises(RuntimeError, match="receipt unavailable"):
            await invoke(manager, token, "run_command", args, "second")
    finally:
        event.remove(Operation, "after_update", interrupt)
    async with manager.db.sessions() as session:
        binding = await session.get(SandboxBinding, (token.task_id, token.epoch))
        assert binding.evidence["draft"] == previous
    with pytest.raises(CallDeferred):
        await invoke(manager, token, "run_command", args, "second")
    assert guest.run.await_count == 2


async def test_seal_can_retry_when_disk_fills_after_receipt(
    workspace_call, monkeypatch
):
    manager, token, guest = workspace_call
    guest.run.return_value = CommandResult(exit_code=7, stdout="", stderr="failed")
    result = await invoke(manager, token, "run_command", {"command": "generate"})
    assert result["exit_code"] == 7
    sandbox = manager.sandboxes
    monkeypatch.setattr(
        sandbox.boxes, "stop", AsyncMock(return_value={"removed": True})
    )
    with monkeypatch.context() as disk:
        disk.setattr(
            workfiles, "install_blob", Mock(side_effect=OSError(errno.ENOSPC, "full"))
        )
        assert await sandbox.release(token.task_id, token, save=True) is None
    saved = await sandbox.release(token.task_id, token, save=True)
    with zipfile.ZipFile(
        sandbox.data / "checkpoints" / (saved["checkpoint"] + ".zip")
    ) as z:
        assert z.read("file") == b"1234"
    assert not list((sandbox.data / "drafts").iterdir())


async def test_present_replays_without_recapturing_the_file(
    workspace_call, monkeypatch
):
    manager, token, _ = workspace_call
    read = AsyncMock(return_value=b"original")
    monkeypatch.setattr(artifacts, "read_guest", read)
    files = {"files": [{"path": "a.txt"}]}
    first = await invoke(manager, token, "present", files)
    read.return_value = b"changed"
    assert await invoke(manager, token, "present", files) == first
    with pytest.raises(OperationConflict):
        await invoke(manager, token, "present", {"files": [{"path": "b.txt"}]})
    read.assert_awaited_once()


async def test_stopping_during_file_capture_prevents_publication(
    workspace_call, monkeypatch
):
    manager, token, _ = workspace_call

    async def interrupted(*args):
        await stop(manager, token.owner, token.conversation_id, token.task_id)
        return b"prepared but unpublished"

    monkeypatch.setattr(artifacts, "read_guest", interrupted)
    with pytest.raises(NoLongerActive):
        await invoke(manager, token, "present", {"files": [{"path": "report.txt"}]})
    async with manager.db.sessions() as session:
        assert await session.scalar(select(Operation)) is None
        assert await session.scalar(select(Artifact)) is None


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


async def test_stop_after_sealing_discards_candidate_even_on_shutdown_retry(
    app, monkeypatch
):
    manager = configure(app)
    sandbox = manager.sandboxes
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(manager, client)
        token = await start(manager, tid)
        monkeypatch.setattr(boxes, "policy", lambda _: {})
        guest = boxes.Attached("box", Mock(spec=Workspace), {})
        monkeypatch.setattr(sandbox.boxes, "acquire", AsyncMock(return_value=guest))
        remove = AsyncMock(side_effect=[None, {"removed": True}])
        monkeypatch.setattr(sandbox.boxes, "stop", remove)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w"):
            pass
        pack = AsyncMock(return_value=(data.getvalue(), 0))
        monkeypatch.setattr(workfiles, "pack", pack)
        async with sandbox.workspace(token):
            pass
        assert await sandbox.release(tid, token, save=True) is None
        await stop(manager, owner, cid, tid)
        assert await sandbox.release(tid) == {}
        assert await sandbox.release(tid) == {}
        pack.assert_awaited_once()
        assert remove.await_count == 2
        async with manager.db.sessions() as session:
            row = await session.get(SandboxBinding, (tid, token.epoch))
            assert row.released_at and row.checkpoint_ref is None
            assert "candidate" not in row.evidence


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
