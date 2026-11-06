"""Bounded, no-follow workspace reads, usable on the host and in a sandbox.

The standalone entry point is sent to the container's isolated Python interpreter;
it has no application dependencies or credentials.
"""

import io
import os
import stat
import sys
import uuid
import zipfile
from pathlib import Path


def open_confined(root: Path, path: str, *, directory: bool = False) -> int:
    parts = path.split("/") if path else []
    if (
        len(path) > 4096
        or any(p in ("", ".", "..") for p in parts)
        or any(c in path for c in ("\\", "\x00"))
    ):
        raise ValueError("Invalid workspace path")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for index, part in enumerate(parts):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            if index < len(parts) - 1 or directory:
                flags |= os.O_DIRECTORY
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if not valid or (not directory and info.st_nlink != 1):
            raise FileNotFoundError("Not an accessible workspace file")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(fd: int, limit: int) -> bytes:
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("Workspace exports require regular, unlinked files")
        data = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
    if len(data) > limit:
        raise ValueError("Workspace export exceeds size limit")
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Workspace file is still being written")
    return data


def read_file(root: Path, relative: str, limit: int) -> bytes:
    return _read(open_confined(root, relative), limit)


def stage_input(root: Path, relative: str, data: bytes, limit: int) -> None:
    """Atomically add an authorized input, retaining an existing editable copy."""
    parts = relative.split("/")
    if (
        len(parts) != 3
        or parts[0] != "inputs"
        or any(part in ("", ".", "..") for part in parts)
        or any(c in relative for c in ("\\", "\x00"))
    ):
        raise ValueError("Invalid task input path")
    if len(data) > limit:
        raise ValueError("Task input exceeds size limit")
    fd = open_confined(root, "", directory=True)
    temporary = ".input-" + uuid.uuid4().hex
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, mode=0o755, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
            )
            os.close(fd)
            fd = child
        target = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o644,
            dir_fd=fd,
        )
        with os.fdopen(target, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(
                temporary,
                parts[-1],
                src_dir_fd=fd,
                dst_dir_fd=fd,
                follow_symlinks=False,
            )
        except FileExistsError:
            # Validate an existing copy without reading it or overwriting edits.
            existing = open_confined(root, relative)
            os.close(existing)
        os.unlink(temporary, dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass
        os.close(fd)


def read_tree(root: Path, relative: str, limit: int) -> bytes:
    total, count = 0, 0
    output = io.BytesIO()

    def walk(fd: int, prefix: str, archive: zipfile.ZipFile, depth: int):
        nonlocal total, count
        if depth > 64:
            raise ValueError("Workspace directory is too deep")
        with os.scandir(fd) as entries:
            for entry in entries:
                count += 1
                if count > 1000:
                    raise ValueError("Workspace export exceeds 1000 entries")
                name = f"{prefix}{entry.name}"
                if any(c in entry.name for c in ("\\", "\x00", "/")):
                    raise ValueError("Invalid workspace path")
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                directory = entry.is_dir(follow_symlinks=False)
                if directory:
                    flags |= os.O_DIRECTORY
                child = os.open(entry.name, flags, dir_fd=fd)
                if directory:
                    try:
                        walk(child, name + "/", archive, depth + 1)
                    finally:
                        os.close(child)
                else:
                    data = _read(child, limit - total)
                    total += len(data)
                    archive.writestr(name, data)

    fd = open_confined(root, relative, directory=True)
    try:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_STORED) as archive:
            walk(fd, "", archive, 0)
    finally:
        os.close(fd)
    return output.getvalue()


if __name__ == "__main__":
    action, relative, maximum = sys.argv[1:]
    if action == "stage":
        stage_input(
            Path("/workspace"),
            relative,
            sys.stdin.buffer.read(int(maximum) + 1),
            int(maximum),
        )
    else:
        reader = read_tree if action == "tree" else read_file
        sys.stdout.buffer.write(reader(Path("/workspace"), relative, int(maximum)))
