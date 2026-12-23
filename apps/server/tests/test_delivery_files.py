"""Delivery references bind immutable, confined bytes to published results."""

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from fastapi import HTTPException
from scenarios import task_row

from orchmesh.platform import artifacts
from orchmesh.platform.admission import file_grants
from orchmesh.storage import Artifact


def upload(root: Path, data: bytes = b"id,price\r\nA1,18\r\n") -> Artifact:
    identifier, name = "input_1", "价格.csv"
    target = root / "inputs" / identifier / name
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    return Artifact(
        id=identifier,
        task_id="input",
        owner_id=uuid4(),
        conversation_id="source",
        name=name,
        path=str(target),
        digest=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )


async def test_staged_file_is_replayable_and_published_only_on_commit(app, tmp_path):
    task = task_row(uuid4(), "conversation")
    data = b"\xef\xbb\xbfabc,123\r\n\x00\xff"
    args = (tmp_path, task.id, "key", 0, "原始凭证.bin", data)
    item = await artifacts.store(*args)
    assert item == await artifacts.store(*args)
    digest = hashlib.sha256(data).hexdigest()
    assert UUID(item["id"]) == uuid5(NAMESPACE_URL, f"{task.id}/key/0/{digest}")
    assert item["path"] == f"@artifacts/{item['id']}/原始凭证.bin"
    sessions = app.state.db.sessions
    async with sessions() as session:
        assert await session.get(Artifact, item["id"]) is None
        artifacts.publish_item(session, tmp_path, task, item)
        await session.flush()
        await session.rollback()
    async with sessions.begin() as session:
        assert await session.get(Artifact, item["id"]) is None
        artifacts.publish_item(session, tmp_path, task, item)
    async with sessions() as session:
        row = await session.get(Artifact, item["id"])
        assert row and row.task_id == task.id and row.owner_id == task.owner_id
        assert row.conversation_id == task.conversation_id
        assert await artifacts.verified_bytes(tmp_path, row) == data


@pytest.mark.parametrize("name", ["", ".", "../x", "/a", "dir/file", "a\\b", "x\0"])
async def test_store_rejects_invalid_names_before_install(tmp_path, name):
    with pytest.raises(ValueError):
        await artifacts.store(tmp_path, "task", "k", 0, name, b"x")
    assert not list(tmp_path.iterdir())


async def test_input_and_output_share_the_same_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "MAX_FILE", 3)
    row = upload(tmp_path, b"abc")
    assert await artifacts.verified_bytes(tmp_path, row) == b"abc"
    await artifacts.store(tmp_path, "task", "k", 0, "x", b"123")
    with pytest.raises(ValueError):
        await artifacts.store(tmp_path, "task", "k", 0, "x", b"1234")
    row.size = 4
    Path(row.path).write_bytes(b"abcd")
    row.digest = hashlib.sha256(b"abcd").hexdigest()
    with pytest.raises(ValueError):
        await artifacts.verified_bytes(tmp_path, row)


@pytest.mark.parametrize(
    "change",
    ["length", "digest", "missing", "path", "identifier", "name", "folder"],
)
async def test_unavailable_or_substituted_grant_fails_closed(tmp_path, change):
    row = upload(tmp_path)
    path = Path(row.path)
    if change == "length":
        path.write_bytes(path.read_bytes() + b"!")
    elif change == "digest":
        path.write_bytes(b"!" * row.size)
    elif change == "missing":
        path.unlink()
    elif change == "path":
        replacement = tmp_path / "other.csv"
        replacement.write_bytes(path.read_bytes())
        row.path = str(replacement)
    elif change == "identifier":
        row.id = "../other"
    elif change == "name":
        row.name = f"../{row.id}/{row.name}"
    else:
        row.task_id = "task"
    with pytest.raises(ValueError, match="Original file unavailable"):
        await artifacts.verified_bytes(tmp_path, row)


@pytest.mark.parametrize("link", ["leaf", "directory", "inputs", "hard"])
async def test_verified_read_refuses_linked_storage_even_if_bytes_match(tmp_path, link):
    row = upload(tmp_path)
    path = Path(row.path)
    other = tmp_path / "other"
    if link == "hard":
        os.link(path, other)
    else:
        if link == "inputs":
            path = path.parent.parent
        elif link == "directory":
            path = path.parent
        path.rename(other)
        path.symlink_to(other)
    with pytest.raises(ValueError):
        await artifacts.verified_bytes(tmp_path, row)


@pytest.mark.parametrize("field", ["digest", "name"])
async def test_forwarding_a_fork_grant_rejects_a_new_revision(app, tmp_path, field):
    row = upload(tmp_path)
    grant = {"id": row.id, "name": row.name, "digest": row.digest}
    branch = SimpleNamespace(id="fork", user_id=row.owner_id, session_fork={})
    parent = task_row(row.owner_id, branch.id, grants=[grant], tools=["collaboration"])
    parent.inputs.request_body["input_ids"] = [row.id]
    async with app.state.db.sessions.begin() as session:
        session.add(row)
        await session.flush()
        assert await file_grants(session, branch, parent, [row.id]) == [grant]
        setattr(row, field, "changed")
        await session.flush()
        with pytest.raises(HTTPException) as error:
            await file_grants(session, branch, parent, [row.id])
        assert error.value.status_code == 404


def test_execution_grant_index_is_disposable_without_editing_frozen_inputs(tmp_path):
    row = upload(tmp_path)
    expected = {"id": row.id, "name": "价格.csv", "digest": row.digest}
    task = task_row(row.owner_id, row.conversation_id, grants=[row.grant])
    remaining = task.frozen_grants
    grant = remaining.pop(row.id)
    assert grant == expected
    grant["name"] = "rewritten.csv"
    assert not remaining
    # Staging consumes its own index. A subsequent turn still verifies the
    # original name and digest, even if the source has since changed.
    row.name = "other.csv"
    assert task.frozen_grants == {row.id: expected}
