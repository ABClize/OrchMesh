"""No-follow file access for authorized FastAPI downloads."""

import os
import stat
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
