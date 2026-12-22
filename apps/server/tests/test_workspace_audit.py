"""Offline reconciliation of committed references and immutable blobs."""

import fcntl
import hashlib
from uuid import uuid4

import pytest
from scenarios import task_row
from test_sandbox_boundary import archive

from orchmesh.platform import artifacts, workfiles
from orchmesh.platform.operations import local_receipt
from orchmesh.platform.workspace_audit import audit
from orchmesh.storage import Artifact, Conversation, PendingAction, SandboxBinding


async def test_cli_never_creates_files_or_reads_a_live_data_directory(tmp_path):
    from orchmesh.cli import audit_workspace
    from orchmesh.config import Settings

    settings = Settings(
        _env_file=None, data_dir=tmp_path, database_dsn="sqlite+aiosqlite:///:memory:"
    )
    with pytest.raises(SystemExit, match="runtime.lock"):
        await audit_workspace(settings, "test")
    assert not list(tmp_path.iterdir())
    with (tmp_path / "runtime.lock").open("x") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(SystemExit, match="Stop the OrchMesh service"):
            await audit_workspace(settings, "test")
    with pytest.raises(SystemExit, match="PostgreSQL"):
        await audit_workspace(settings, "test")
    assert [p.name for p in tmp_path.iterdir()] == ["runtime.lock"]


async def test_audit_distinguishes_published_fork_and_interrupted_install(
    app, tmp_path
):
    task = task_row(uuid4(), "original")
    data = b"company-secret"
    args = (tmp_path, task.id, "show")
    published = await artifacts.store(*args, 0, "private-file", data)
    candidate = await artifacts.store(*args, 1, "other-private-file", data)
    fork = workfiles.checkpoint(tmp_path, archive("fork"), 1024)
    abandoned = workfiles.checkpoint(tmp_path, archive("candidate"), 1024)
    async with app.state.db.sessions.begin() as session:
        session.add(task)
        artifacts.publish_item(session, tmp_path, task, published)
        session.add(
            Conversation(
                id="fork",
                user_id=task.owner_id,
                session_fork={"checkpoint": fork, "input_ids": [published["id"]]},
            )
        )
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert report.checked == 2
    assert report.candidates == [
        f"artifacts/{candidate['id']}",
        f"checkpoints/{abandoned}.zip",
    ]
    assert not report.missing and not report.invalid
    assert "private-file" not in str(report)
    assert "company-secret" not in str(report)
    assert (tmp_path / candidate["path"][1:]).read_bytes() == data
    assert (tmp_path / "checkpoints" / f"{abandoned}.zip").exists()


async def test_unsettled_work_protects_staged_files_and_checkpoint_candidates(
    app, tmp_path
):
    task = task_row(uuid4(), "live", outcome=None)

    def save(name):
        return workfiles.checkpoint(tmp_path, archive(name), 1024)

    task.inputs.execution_spec["checkpoint"] = save("initial")
    staged = await artifacts.store(tmp_path, task.id, "show", 0, "private", b"abc")
    result = {"kind": "orchmesh.files.v1", "files": [staged]}
    extra = save("interrupted")
    async with app.state.db.sessions.begin() as session:
        task.pause_id = "p"
        session.add_all(
            [
                task,
                local_receipt(task, "show", "present", {}, result),
                SandboxBinding(
                    task_id=task.id,
                    generation=1,
                    creation_key="box",
                    checkpoint_ref=save("prior"),
                    evidence={"candidate": save("sealing")},
                ),
                PendingAction(
                    task_id=task.id,
                    pause_id="p",
                    call_id="finish",
                    kind="join",
                    wait_mode="all",
                    depends_on=["child"],
                    payload={"result": {"checkpoint": save("joining")}},
                ),
            ]
        )
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert report.checked == 5
    assert not report.invalid and not report.missing and not report.candidates
    assert report.in_flight and report.deferred == [f"checkpoints/{extra}.zip"]


async def test_legacy_downloads_are_confined_and_missing_rows_never_become_candidates(
    app, tmp_path
):
    old = task_row(uuid4(), "archived", legacy=True)
    identifier = str(uuid4())
    data = b"office"
    name = "business-plan"
    path = tmp_path / "tasks" / old.id / "artifacts" / identifier / name
    workfiles.install_blob(path, data)
    legacy = Artifact(
        id=identifier,
        owner_id=old.owner_id,
        task_id=old.id,
        conversation_id=old.conversation_id,
        name=name,
        path=str(path),
        size=len(data),
        digest=hashlib.sha256(data).hexdigest(),
    )
    uploaded = str(uuid4())
    workfiles.install_blob(tmp_path / "inputs" / uploaded / name, data)
    async with app.state.db.sessions.begin() as session:
        session.add_all(
            [
                old,
                legacy,
                Conversation(
                    id="fork",
                    user_id=old.owner_id,
                    session_fork={"input_ids": [identifier, uploaded]},
                ),
            ]
        )
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert not report.invalid and not report.candidates
    assert report.missing == [f"record/{uploaded}"]
    path.unlink()
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert f"artifacts/{identifier}" in report.missing


async def test_audit_checks_missing_changed_and_unsafe_references_without_disclosure(
    app, tmp_path
):
    task = task_row(uuid4(), "source")
    task.resolution["checkpoint"] = "a" * 64
    async with app.state.db.sessions.begin() as session:
        session.add(task)
        for i in range(2):
            item = await artifacts.store(
                tmp_path, task.id, "show", i, "privacy", b"abc"
            )
            artifacts.publish_item(session, tmp_path, task, item)
    paths = list((tmp_path / "artifacts").glob("*/privacy"))
    paths[0].write_bytes(b"bad")
    paths[1].unlink()
    paths[1].symlink_to(paths[0])
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "leak").symlink_to(tmp_path / "artifacts")
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert report.invalid == sorted(f"artifacts/{p.parent.name}" for p in paths)
    assert report.missing == [f"checkpoints/{'a' * 64}.zip"]
    assert report.skipped == 1
    assert "privacy" not in str(report) and "leak" not in str(report)


async def test_audit_never_prints_malformed_storage_keys_as_file_ids(app, tmp_path):
    async with app.state.db.sessions.begin() as session:
        session.add(
            Conversation(
                id="incomplete",
                user_id=uuid4(),
                session_fork={"checkpoint": "private-reference"},
            )
        )
    async with app.state.db.sessions() as session:
        with pytest.raises(ValueError, match="Invalid storage reference"):
            await audit(session, tmp_path)


async def test_present_requires_published_rows_only_for_selected_deliveries(
    app, tmp_path
):
    regular = task_row(uuid4(), "regular")
    child = task_row(regular.owner_id, "regular", parent=regular.id, root=regular.id)
    async with app.state.db.sessions.begin() as session:
        for task in (regular, child):
            files = [
                await artifacts.store(tmp_path, task.id, "show", i, f"file{i}", b"abc")
                for i in range(2)
            ]
            result = {"kind": "orchmesh.files.v1", "files": files}
            session.add_all([task, local_receipt(task, "show", "present", {}, result)])
            artifacts.publish_item(session, tmp_path, task, files[0])
            if task is child:
                task.resolution["delivery"] = files[0]
            else:
                lost = files[1]["id"]
    async with app.state.db.sessions() as session:
        report = await audit(session, tmp_path)
    assert not report.candidates and report.missing == [f"record/{lost}"]
