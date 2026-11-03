"""Locate and read native DSH logs without acquiring a Session writer."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..storage import Task


@dataclass(frozen=True)
class SessionLog:
    available: bool
    count: int | None
    events: list[dict]
    inherited_event_count: int = 0


def binding(settings: Settings, task: Task) -> tuple[Path, str]:
    """A null binding always denotes the original isolated Task storage."""
    if task.session_id is None:
        return settings.data_dir / "tasks" / task.id / "sessions", task.id
    return settings.data_dir / "dsh" / "sessions", task.session_id


async def _inspect(
    settings: Settings,
    root: Path,
    session_id: str,
    offset: int | None = None,
    length: int | None = None,
) -> SessionLog:
    if not root.is_dir():
        return SessionLog(available=False, count=0, events=[])
    args = [
        "node",
        str(settings.runtime_dir / "session-info.mjs"),
        str(root),
        session_id,
    ]
    if offset is not None:
        args.append(str(offset))
        if length is not None:
            args.append(str(length))
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        output, _ = await asyncio.wait_for(proc.communicate(), 15)
        if proc.returncode:
            raise RuntimeError("Session log temporarily unavailable")
        result = json.loads(output)
        return SessionLog(
            available=result["available"],
            count=result.get("count"),
            events=result.get("events", []),
            inherited_event_count=result.get("inheritedEventCount", 0),
        )
    except TimeoutError as exc:
        raise RuntimeError("Session log read timed out") from exc
    except (KeyError, ValueError, TypeError) as exc:
        raise RuntimeError("Session log temporarily unavailable") from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def stat(settings: Settings, root: Path, session_id: str) -> int | None:
    """Return the real persisted event count, without cold-reader repairs."""
    result = await _inspect(settings, root, session_id)
    return result.count if result.available else None


async def read(
    settings: Settings,
    root: Path,
    session_id: str,
    offset: int = 0,
    length: int | None = None,
) -> SessionLog:
    return await _inspect(settings, root, session_id, offset, length)
