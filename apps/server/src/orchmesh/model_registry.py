"""Private model configuration; environment is the bootstrap fallback."""

import json
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import ModelProfile, Settings

if TYPE_CHECKING:
    from .storage import Database


async def lock_model_catalog(session: AsyncSession, *, editing: bool = False) -> None:
    """Also usable inside a DBOS-owned admission transaction."""
    if session.get_bind().dialect.name == "postgresql":
        lock = (
            func.pg_advisory_xact_lock if editing else func.pg_advisory_xact_lock_shared
        )
        await session.execute(
            select(lock(func.hashtextextended("orchmesh.model-catalog", 0)))
        )


@asynccontextmanager
async def model_transaction(
    settings: Settings, db: "Database", *, editing: bool = False
) -> AsyncIterator[AsyncSession]:
    """Hold the catalog revision through task commit or the entire edit."""
    if db.engine.dialect.name != "postgresql":
        # SQLite tests have no advisory locks.
        async with settings._model_lock, db.sessions.begin() as session:
            yield session
        return
    async with db.sessions.begin() as session:
        await lock_model_catalog(session, editing=editing)
        yield session


def catalog_path(settings: Settings) -> Path:
    return settings.data_dir / "platform-models.json"


def stored_catalog(settings: Settings) -> tuple[list[ModelProfile], str, str] | None:
    path = catalog_path(settings)
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    return (
        [ModelProfile.model_validate(p) for p in data["models"]],
        data["default"],
        data["revision"],
    )


def write_catalog(
    settings: Settings, models: list[ModelProfile], default: str, revision: str
) -> None:
    # Same-directory replacement makes reads see either complete revision. Only
    # the single API owner writes, under the catalog's exclusive lock.
    path = catalog_path(settings)
    data = {
        "default": default,
        "revision": revision,
        "models": [
            {**p.model_dump(mode="json"), "api_key": p.api_key.get_secret_value()}
            for p in models
        ],
    }
    write_private(path, data)


def write_private(path: Path, data: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".config-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
