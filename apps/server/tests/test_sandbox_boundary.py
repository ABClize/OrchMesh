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
