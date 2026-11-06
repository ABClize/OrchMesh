"""Task-scoped scratch retires only after durable output and writers settle."""

import hashlib
import inspect
import io
import json
import os
import uuid
import zipfile
from contextlib import aclosing
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import authenticated
from test_session_lifecycle import admit, configure, persisted_events

from orchmesh.platform import artifacts
from orchmesh.platform import engine as engine_module
from orchmesh.storage import Artifact, Task
from orchmesh.workspace_access import read_file, read_tree, stage_input


async def terminal(app, monkeypatch, status="completed"):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, tid = await admit(manager, client)
    root = manager.sandboxes.root(tid)
    (root / "skills").mkdir(parents=True)
    (root / "skills/snapshot").write_text("temporary")
    (root / "effective-prompt.json").write_text("retained trace")
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        task.status = status
        task.session_start_seq, task.session_end_seq = 0, 3
    return manager, owner, cid, tid, root


async def test_committed_artifact_download_and_future_input_survive_scratch_cleanup(
    app, monkeypatch
):
    manager, owner, cid, tid, root = await terminal(app, monkeypatch)
    async with manager.db.sessions() as session:
        workspace = manager.sandboxes.workspace(await session.get(Task, tid))
    (workspace / "draft-skill/scripts").mkdir(parents=True)
    (workspace / "draft-skill/SKILL.md").write_text("persistent skill draft")
    (workspace / "draft-skill/scripts/run.py").write_text("print('persistent script')")
    historical = root / "work/old.txt"
    historical.parent.mkdir()
    historical.write_text("historical file")
    data = b"final report\n"
    reader = AsyncMock(return_value=data)
    monkeypatch.setattr(manager.sandboxes, "read_file", reader)
    message = {
        "role": "toolResult",
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "kind": "dsh.deliverables",
                        "files": [{"path": "/workspace/report.txt"}],
                    }
                ),
            }
        ],
    }
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        messages = await artifacts.capture(manager, session, task, [message])
        task.messages = messages
        record = await session.get(
            Artifact,
            str(uuid.uuid5(uuid.NAMESPACE_URL, tid + ":report.txt")),
        )
        artifact_id = record.id
        path = Path(record.path)
    reader.assert_awaited_once_with(tid, "report.txt")
    assert await manager.workspaces.reclaim(tid)
    assert not (root / "skills").exists()
    assert historical.read_text() == "historical file"
    assert path.read_bytes() == data
    assert (workspace / "draft-skill/SKILL.md").read_text() == "persistent skill draft"
    assert (root / "effective-prompt.json").read_text() == "retained trace"
    assert not await manager.workspaces.reclaim(tid)
    manager.sandboxes.release.assert_awaited_once_with(tid)
    client, stranger = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(client), aclosing(stranger):
        url = f"/api/workspace/file?path=@artifacts/{artifact_id}/report.txt"
        response = await client.get(url)
        assert response.status_code == 200 and response.content == data
        assert (await stranger.get(url)).status_code == 404
        following = await manager.admit(
            owner, cid, "Revise saved report", "workspace-followup"
        )
    async with manager.db.sessions() as session:
        task = await session.get(Task, following)
        assert manager.sandboxes.workspace(task) == workspace
        assert (
            manager.sandboxes.workspace(task) / "draft-skill/scripts/run.py"
        ).is_file()
        assert artifact_id in [item["id"] for item in task.context]
        assert (await session.get(Task, tid)).workspace_cleaned_at


async def test_workspace_scope_separates_conversations_owners_and_concurrent_children(
    app, monkeypatch
):
    manager, owner, cid, tid, _ = await terminal(app, monkeypatch)
    async with manager.db.sessions() as session:
        parent = await session.get(Task, tid)
    original = manager.sandboxes.workspace(parent)
    original.mkdir(parents=True)
    (original / "private.txt").write_text("parent private")
    for changes in (
        {"conversation_id": cid + "-other"},
        {"owner_id": uuid.uuid4()},
        {"id": "child-one", "parent_id": tid},
        {"id": "child-two", "parent_id": tid},
    ):
        separate = Task(
            id=changes.get("id", tid),
            owner_id=changes.get("owner_id", owner),
            conversation_id=changes.get("conversation_id", cid),
            parent_id=changes.get("parent_id"),
        )
        path = manager.sandboxes.workspace(separate)
        assert path != original
        path.mkdir(parents=True)
        assert not (path / "private.txt").exists()
    # Untrusted conversation identifiers never become filesystem path segments.
    parent.conversation_id = "../../elsewhere"
    assert manager.sandboxes.workspace(parent).is_relative_to(
        manager.settings.data_dir / "workspaces" / str(owner)
    )


async def test_followup_retries_previous_container_cleanup_and_keeps_workfiles(
    app, monkeypatch
):
    manager, owner, cid, tid, root = await terminal(app, monkeypatch)
    async with manager.db.sessions() as session:
        previous = await session.get(Task, tid)
    work = manager.sandboxes.workspace(previous)
    work.mkdir(parents=True)
    (work / "progress.txt").write_text("saved progress")
    manager.sandboxes.release.side_effect = RuntimeError("Docker unavailable")
    assert not await manager.workspaces.reclaim(tid)
    manager.sandboxes.release.side_effect = None
    following = Task(id="following", owner_id=owner, conversation_id=cid)
    await manager.workspaces.prepare(following)
    assert not (root / "skills").exists()
    assert (work / "progress.txt").read_text() == "saved progress"
    async with manager.db.sessions() as session:
        assert (await session.get(Task, tid)).workspace_cleaned_at


def test_input_staging_retains_edits_adds_inputs_and_rejects_linked_paths(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    stage_input(root, "inputs/one/report.txt", b"original", 100)
    target = root / "inputs/one/report.txt"
    assert target.read_bytes() == b"original" and target.stat().st_nlink == 1
    target.write_text("edited")
    stage_input(root, "inputs/one/report.txt", b"original", 100)
    stage_input(root, "inputs/two/new.txt", b"new input", 100)
    assert target.read_text() == "edited"
    assert (root / "inputs/two/new.txt").read_bytes() == b"new input"
    assert not list(root.rglob(".input-*"))
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "inputs/link").symlink_to(outside)
    (root / "inputs/one/link").symlink_to(outside / "file")
    os.link(target, root / "inputs/one/hardlink")
    for path in (
        "inputs/link/file",
        "inputs/one/link",
        "inputs/one/hardlink",
        "../outside/file",
        "inputs/../file",
    ):
        with pytest.raises((OSError, ValueError)):
            stage_input(root, path, b"forbidden", 100)
    with pytest.raises(ValueError, match="size limit"):
        stage_input(root, "inputs/three/large", b"too big", 1)
    assert not list(outside.iterdir())
    assert not list(root.rglob(".input-*"))


@pytest.mark.parametrize("status", ["queued", "running", "waiting"])
async def test_unsettled_tasks_keep_scratch(app, monkeypatch, status):
    manager, _, _, tid, root = await terminal(app, monkeypatch, status)
    assert not await manager.workspaces.reclaim(tid)
    assert (root / "skills/snapshot").exists()
    manager.sandboxes.release.assert_not_awaited()


@pytest.mark.parametrize("busy", ["live", "cleanup_pending"])
async def test_terminal_status_does_not_delete_an_active_writer(app, monkeypatch, busy):
    manager, _, _, tid, root = await terminal(app, monkeypatch, "stopped")
    if busy == "live":
        manager.live[tid] = object()
    else:
        manager.cleanup_pending.add(tid)
    assert not await manager.workspaces.reclaim(tid)
    assert (root / "skills").is_dir()
    manager.live.pop(tid, None)
    manager.cleanup_pending.discard(tid)
    assert await manager.workspaces.reclaim(tid)


async def test_unsealed_and_corrupt_output_keep_their_files(app, monkeypatch):
    manager, owner, cid, tid, root = await terminal(app, monkeypatch)
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        task.session_end_seq = None
    assert not await manager.workspaces.reclaim(tid)
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        task.session_end_seq = 3
        session.add(
            Artifact(
                id="missing",
                task_id=tid,
                owner_id=owner,
                conversation_id=cid,
                name="missing.txt",
                path=str(root / "artifacts/missing.txt"),
                digest=hashlib.sha256(b"expected").hexdigest(),
                size=8,
            )
        )
    assert not await manager.workspaces.reclaim(tid)
    assert (root / "skills").is_dir()
    manager.sandboxes.release.assert_not_awaited()


async def test_startup_retries_failed_container_removal_without_changing_task_result(
    app, monkeypatch
):
    manager, _, _, tid, root = await terminal(app, monkeypatch)
    manager.sandboxes.release.side_effect = RuntimeError("Docker unavailable")
    assert not await manager.workspaces.reclaim(tid)
    assert (root / "skills").is_dir()
    async with manager.db.sessions() as session:
        task = await session.get(Task, tid)
        assert task.status == "completed" and task.workspace_cleaned_at is None
    manager.sandboxes.release.side_effect = None
    await manager.workspaces.reclaim_terminal()
    assert not (root / "skills").exists()


async def test_failed_artifact_capture_keeps_unsealed_execution_files(app, monkeypatch):
    manager, _, _, tid, root = await terminal(app, monkeypatch, "running")
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        task.session_end_seq = None
    capture = artifacts.capture
    monkeypatch.setattr(
        artifacts,
        "capture",
        AsyncMock(side_effect=OSError("Artifact disk unavailable")),
    )
    result = {"phase": "completed", "events": persisted_events(), "endSeqExclusive": 10}
    with pytest.raises(OSError, match="Artifact disk unavailable"):
        await inspect.unwrap(engine_module.publish)(tid, result)
    assert not await manager.workspaces.reclaim(tid)
    manager.sandboxes.release.assert_not_awaited()
    assert (root / "skills/snapshot").is_file()
    async with manager.db.sessions() as session:
        task = await session.get(Task, tid)
        assert task.status == "running" and task.session_end_seq is None
    monkeypatch.setattr(artifacts, "capture", capture)
    await inspect.unwrap(engine_module.publish)(tid, result)
    assert not (root / "skills").exists()


async def test_worker_phase_and_persistent_wait_preserve_container_until_publish(
    app, monkeypatch
):
    manager, _, _, tid, root = await terminal(app, monkeypatch, "running")
    monkeypatch.setattr(manager, "final_events", AsyncMock())
    for phase in ("execution", "dependencies", "question"):
        monkeypatch.setattr(
            manager, "_run", AsyncMock(return_value={"phase": phase, "events": []})
        )
        result = await manager.run(tid, False, None)
        await inspect.unwrap(engine_module.publish)(tid, result)
        assert (root / "skills").is_dir()
        manager.sandboxes.release.assert_not_awaited()
    result = {"phase": "completed", "events": [], "endSeqExclusive": 4}
    monkeypatch.setattr(manager, "_run", AsyncMock(return_value=result))
    await manager.run(tid, True, None)
    manager.sandboxes.release.assert_not_awaited()
    await inspect.unwrap(engine_module.publish)(tid, result)
    manager.sandboxes.release.assert_awaited_once_with(tid)


def test_confined_exports_reject_links_traversal_and_oversize(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "file").write_bytes(b"1234")
    (root / "symlink").symlink_to(root / "file")
    os.link(root / "file", root / "hardlink")
    for path in ("../file", "/file", "symlink", "hardlink"):
        with pytest.raises((ValueError, OSError)):
            read_file(root, path, 10)
    (root / "plain").write_bytes(b"1234")
    with pytest.raises(ValueError, match="size limit"):
        read_file(root, "plain", 3)
    (root / "bundle").mkdir()
    (root / "bundle/SKILL.md").write_text("skill")
    archive = read_tree(root, "bundle", 10)
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        assert bundle.read("SKILL.md") == b"skill"
    (root / "bundle/escape").symlink_to(tmp_path)
    with pytest.raises((ValueError, OSError)):
        read_tree(root, "bundle", 10)
