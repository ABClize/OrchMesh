"""Transfer plain files across the sandbox. Never extract a workspace on the host."""

import asyncio
import base64
import hashlib
import io
import os
import secrets
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from pydantic_ai.workspaces import Workspace

MAX_ENTRIES = 10_000
OVERHEAD = 8 * 1024**2


def workspace_path(path: str, *, directory: bool = False) -> str:
    relative = path.removeprefix("/workspace/")
    if directory and path in (".", "/workspace", "/workspace/"):
        return "."
    p = PurePosixPath(relative)
    if (
        p.is_absolute()
        or not p.parts
        or ".." in p.parts
        or "\\" in relative
        or any(ord(c) < 32 for c in relative)
        or len(relative.encode()) > 4096
        or any(len(part.encode()) > 255 for part in p.parts)
    ):
        raise ValueError("Invalid path")
    return str(p)


def install_blob(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                if path.is_symlink() or path.read_bytes() != data:
                    raise ValueError("An immutable file changed")
            directory = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            tmp.unlink(missing_ok=True)


def validate_archive(data: bytes, limit: int) -> None:
    if len(data) > limit + OVERHEAD:
        raise ValueError("Archive exceeds quota")
    total = 0
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(archive.infolist()) > MAX_ENTRIES:
                raise ValueError("Too many files")
            # Keep each path adjacent to its first descendant, regardless of
            # ZIP order. A file occupying a parent would make restore fail.
            previous = None
            for item in sorted(
                archive.infolist(), key=lambda i: i.filename.removesuffix("/") + "/"
            ):
                name = item.filename.removesuffix("/")
                total += item.file_size
                kind = stat.S_IFMT(item.external_attr >> 16)
                if (
                    total > limit
                    or item.orig_filename != item.filename
                    or name != workspace_path(name)
                    or (previous and name == previous.filename.removesuffix("/"))
                    or (
                        previous
                        and not previous.is_dir()
                        and name.startswith(previous.filename + "/")
                    )
                    or item.compress_type != zipfile.ZIP_STORED
                    or item.compress_size != item.file_size
                    or item.flag_bits & 1
                    or kind != (stat.S_IFDIR if item.is_dir() else stat.S_IFREG)
                    or (item.is_dir() and item.file_size)
                ):
                    raise ValueError("Unsafe checkpoint")
                previous = item
            if archive.testzip() is not None:
                raise ValueError("Corrupt checkpoint")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError("Invalid checkpoint") from exc


def checkpoint(data_dir: Path, data: bytes, limit: int) -> str:
    validate_archive(data, limit)
    digest = hashlib.sha256(data).hexdigest()
    install_blob(data_dir / "checkpoints" / (digest + ".zip"), data)
    return digest


# These small, one-shot utilities run in the guest as its unprivileged user.
# A hostile guest can lie about stat, change paths and emit arbitrary bytes.
# Reads, archive metadata, checksums and publication limits are checked again here.
_PACK = r"""
import os, pathlib, stat, sys, zipfile
root=pathlib.Path(sys.argv[1])
assert root.is_dir() and root.resolve()==root
size=count=skipped=0
def fail(error):
    raise error
with zipfile.ZipFile(sys.argv[2],"x",strict_timestamps=False) as out:
    for directory,dirs,files in os.walk(root,onerror=fail):
        for name in sorted([*dirs,*files]):
            item=pathlib.Path(directory)/name
            info=item.lstat()
            if not ((stat.S_ISREG(info.st_mode) and info.st_nlink==1)
                    or stat.S_ISDIR(info.st_mode)):
                skipped+=1
                continue
            count+=1
            if stat.S_ISREG(info.st_mode):
                size+=info.st_size
            if size>int(sys.argv[3]) or count>int(sys.argv[4]):
                sys.exit(42)
            out.write(item,item.relative_to(root))
print(skipped)
"""

_RESTORE = r"""
import pathlib,sys,zipfile
with zipfile.ZipFile(sys.argv[1]) as archive:
    for item in archive.infolist():
        path=pathlib.Path(archive.extract(item,'/workspace'))
        if not item.is_dir():
            path.chmod(0o700 if item.external_attr>>16 & 0o111 else 0o600)
"""

_READ = r"""
import os,stat,sys,base64
path=sys.argv[1]
assert os.path.realpath(path)==path
with open(path,'rb') as f:
    info=os.fstat(f.fileno())
    assert stat.S_ISREG(info.st_mode) and info.st_nlink==1
    start=int(sys.argv[2])
    f.seek(start)
    print(info.st_size)
    print(base64.b64encode(f.read(int(sys.argv[3]))).decode())
"""


async def read_guest(ws: Workspace, path: str, limit: int) -> bytes:
    # Keep transfers below the command output cap. Bound the result even if the guest
    # lies about file size or replaces a file with an infinite stream.
    chunk = 6 * 1024**2  # 8 MiB base64, below Harness's 10 MiB output cap.
    data = bytearray()
    size = None
    while size is None or len(data) < size:
        res = await ws.run(
            ["/usr/bin/python3", "-I", "-c", _READ, path, str(len(data)), str(chunk)],
            timeout=12,
        )
        if res.exit_code:
            raise ValueError("Cannot read file")
        before, _, after = res.stdout.partition("\n")
        total = int(before)
        if total < 0 or total > limit or (size is not None and total != size):
            raise ValueError("File too large or changed while reading")
        size = total
        part = base64.b64decode(after.strip(), validate=True)
        if len(part) != min(chunk, size - len(data)):
            raise ValueError("Incomplete transfer")
        data.extend(part)
    return bytes(data)


async def pack(ws: Workspace, relative: str, limit: int) -> tuple[bytes, int]:
    root = str(PurePosixPath("/workspace") / workspace_path(relative, directory=True))
    target = "/tmp/" + secrets.token_hex(18) + ".zip"
    try:
        async with asyncio.timeout(180):
            res = await ws.run(
                [
                    "/usr/bin/python3",
                    "-I",
                    "-c",
                    _PACK,
                    root,
                    target,
                    str(limit),
                    str(MAX_ENTRIES),
                ],
                timeout=60,
            )
            if res.exit_code:
                raise ValueError("Workspace cannot be archived")
            return await read_guest(ws, target, limit + OVERHEAD), int(
                res.stdout.strip()
            )
    finally:
        await ws.run(["/usr/bin/rm", "-f", target], timeout=5)


async def restore(ws: Workspace) -> None:
    res = await ws.run(
        ["/usr/bin/python3", "-I", "-c", _RESTORE, "/seed/workspace.zip"], timeout=60
    )
    if res.exit_code:
        raise ValueError("Cannot restore workspace")
