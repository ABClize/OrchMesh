"""One durable workflow per Task. Runtime state is never an admission authority."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator, KeysView
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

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

    @property
    def active_runs(self) -> KeysView[str]:
        return self._runs.keys()

    @asynccontextmanager
    async def model_run(self, tid: str) -> AsyncIterator[None]:
        async with self.model_slots:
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
        quote: str | None = None,
        agent_id: str | None = None,
    ) -> str:
        try:
            return await admit_root(
                self,
                owner,
                conversation_id,
                prompt,
                request_id,
                skills=skills,
                quote=quote,
                agent_id=agent_id,
            )
        except IntegrityError as exc:
            # The same key may race between *different* locked conversations.
            # Never turn an unrelated storage error into a successful admission.
            if "uq_task_request" not in str(exc.orig):
                raise
            raise HTTPException(409, "请求编号已被使用") from None
