"""One durable workflow per Task. Runtime state is never an admission authority."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator, KeysView
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from ..config import Settings
from ..storage import Database
from .admission import admit_root
from .dispatch import Dispatch
from .sandboxes import Sandboxes


class Tasks(Dispatch):
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.sandboxes = Sandboxes(self)
        self.http: Any = None
        self.live: dict[str, list[dict]] = {}
        self._runs: dict[str, asyncio.Event] = {}
        self.model_slots = asyncio.Semaphore(settings.max_active_runs)
        self.tool_slots = asyncio.Semaphore(settings.max_active_runs)

    @property
    def active_runs(self) -> KeysView[str]:
        return self._runs.keys()

    def model_run(self, tid: str):
        return self._worker(tid, self.model_slots)

    def tool_run(self, tid: str):
        return self._worker(tid, self.tool_slots)

    @asynccontextmanager
    async def _worker(self, tid: str, slots: asyncio.Semaphore) -> AsyncIterator[None]:
        async with slots:
            if tid in self._runs:
                raise RuntimeError("Task already running")
            self._runs[tid] = asyncio.Event()
            try:
                yield
            finally:
                self._runs.pop(tid).set()

    async def wait_for_exit(self, tid: str) -> None:
        # Cancellation can finish in DBOS before an async tool has unwound.
        if done := self._runs.get(tid):
            await done.wait()

    @contextmanager
    def preview(self, tid: str) -> Iterator[None]:
        # The preview outlives model execution until disk sealing and SQL commit.
        self.live[tid] = []
        try:
            yield
        finally:
            self.live.pop(tid, None)

    async def admit(
        self,
        owner: uuid.UUID,
        conversation_id: str,
        prompt: str,
        request_id: str,
        *,
        skills: list[dict] | None = None,
        delegable_file_ids: list[str] | None = None,
        quote: str | None = None,
        expected_published_version: str | None = None,
    ) -> str:
        return await admit_root(
            self,
            owner,
            conversation_id,
            prompt,
            request_id,
            skills=skills,
            delegable_file_ids=delegable_file_ids,
            quote=quote,
            expected_published_version=expected_published_version,
        )
