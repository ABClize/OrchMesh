"""Host-side trust boundaries. The KVM tests run separately on a capable machine."""

import io
import os
import stat
import zipfile

import pytest

from orchmesh.platform.boxes import Boxes, process_identity, still_running
from orchmesh.platform.workfiles import (
    checkpoint,
    install_blob,
    validate_archive,
    workspace_path,
)


@pytest.mark.parametrize(
    "path",
    [
        "/skills/x",
        "/inputs/file",
        "a/../../x",
        "/workspace/../proc",
        "/workspace",
        "/workspace//etc",
        "/root/.ssh",
        "a\\b",
        "a\x00.txt",
    ],
)
def test_write_paths_are_confined(path):
    with pytest.raises(ValueError):
        workspace_path(path)


def test_cli_and_relative_paths_coincide():
    assert (
        workspace_path("dir/文档.md")
        == workspace_path("/workspace/dir/文档.md")
        == "dir/文档.md"
    )


def archive(path="a/文档.md", mode=stat.S_IFREG):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        info = zipfile.ZipInfo(path)
        info.external_attr = (mode | 0o640) << 16
        z.writestr(info, b"1234")
    return data.getvalue()


def test_checkpoint_rejects_untrusted_metadata(tmp_path):
    for path in ("../x", "/etc/shadow", "a/../b", "dir\\bad", "a//xx"):
        with pytest.raises(ValueError):
            validate_archive(archive(path), 1024)
    for kind in (stat.S_IFLNK, stat.S_IFSOCK, stat.S_IFCHR):
        with pytest.raises(ValueError):
            validate_archive(archive(mode=kind), 1024)
    with pytest.raises(ValueError):
        validate_archive(archive(), 3)
    original = archive()
    ref = checkpoint(tmp_path, original, 1024)
    assert checkpoint(tmp_path, original, 1024) == ref
    location = tmp_path / "checkpoints" / (ref + ".zip")
    assert location.read_bytes() == original
    with pytest.raises(ValueError):
        install_blob(location, b"other")
    assert location.read_bytes() == original


def test_pid_reuse_does_not_identify_a_previous_vm():
    evidence = process_identity(os.getpid())
    assert still_running(evidence)
    assert not still_running({**evidence, "start": "obsolete"})
    assert not still_running({**evidence, "boot": "older boot"})


def test_networked_box_uses_one_strictly_readonly_grant_tree(tmp_path, monkeypatch):
    import boxlite

    config = {
        "hosts": ["pypi.org"],
        "image": "/i",
        "memory": 512,
        "uid": 1000,
        "gid": 1000,
    }
    root = tmp_path / "grants" / "one"
    for leaf in ("inputs", "skills", "seed"):
        (root / leaf).mkdir(parents=True)
    monkeypatch.setattr(boxlite, "BoxOptions", lambda **kw: kw)
    opts = Boxes.options(root, config)
    assert opts["volumes"] == [(str(root), "/mnt/grants", True)]
    assert opts["network"].outbound.allow_net == ["pypi.org"]
    assert opts["network"].inbound.mode == "disabled"
    (root / "private").write_text("not a grant")
    with pytest.raises(ValueError):
        Boxes.options(root, config)
    (root / "private").unlink()
    (root / "seed").rmdir()
    (root / "seed").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        Boxes.options(root, config)


def test_box_requires_reserved_cpu_and_memory():
    from types import SimpleNamespace

    config = {"image": "/i", "memory": 512, "hosts": []}
    info = SimpleNamespace(
        cpus=1,
        memory_mib=512,
        image="rootfs:/i",
        network=SimpleNamespace(
            inbound=SimpleNamespace(mode="disabled"),
            outbound=SimpleNamespace(mode="disabled", allow_net=[]),
            published_ports=[],
        ),
    )
    Boxes.verify(info, config)
    for cpu, memory in [(2, 512), (1, 1024), (1, 256)]:
        info.cpus, info.memory_mib = cpu, memory
        with pytest.raises(ValueError, match="policy"):
            Boxes.verify(info, config)


async def test_initialization_failure_is_retired_only_when_inactive(tmp_path):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    state = SimpleNamespace(status="failed", pid=None)
    info = SimpleNamespace(id="old", state=state)
    runtime = AsyncMock()
    runtime.get_info.return_value = info
    boxes = Boxes(SimpleNamespace(data_dir=tmp_path))
    boxes._runtime = runtime
    evidence = {"process": process_identity(os.getpid())}
    assert await boxes.stop("name", "old", evidence) is None
    with pytest.raises(ValueError, match="unrelated"):
        await boxes.stop("name", "another", {})
    state.status = "stopping"
    assert await boxes.stop("name", None, {}) is None
    state.status, state.pid = "failed", os.getpid()
    assert await boxes.stop("name", None, {}) is None
    runtime.remove.assert_not_called()

    state.pid = None
    runtime.get_info.side_effect = [info, None, None]
    proof = await boxes.stop("name", None, {})
    assert proof and proof["removed"] and proof["instance_id"] == "old"
    assert proof["process"] is None and proof["exited"] is None
    runtime.remove.assert_awaited_once_with("old", force=False)
    runtime.get.assert_not_called()
