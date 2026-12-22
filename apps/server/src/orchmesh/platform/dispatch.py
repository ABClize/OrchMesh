"""The only bridge from business transactions to DBOS system tables."""

from collections.abc import Iterable

from dbos import DBOSClient, SendMessage
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings

QUEUE = "orchmesh-tasks-v2"
VERSION = "orchmesh-v2.21"


class Dispatch:
    settings: Settings
    client: DBOSClient | None = None

    def require_client(self) -> DBOSClient:
        if self.client is None:
            raise HTTPException(503, "任务服务暂未就绪")
        return self.client

    async def enqueue(
        self, session: AsyncSession, name: str, identity: str, *args: object
    ) -> None:
        client = self.require_client()
        await session.flush()
        connection = await session.connection()
        await connection.run_sync(
            lambda sync: client.enqueue_in_transaction(
                sync,
                {
                    "workflow_name": name,
                    "workflow_id": identity,
                    "queue_name": QUEUE,
                    "app_version": VERSION,
                },
                *args,
            )
        )

    async def wake(
        self,
        session: AsyncSession,
        recipients: Iterable[tuple[str, str]],
        event: str,
    ) -> None:
        signals = [
            SendMessage(
                tid,
                pause,
                topic=f"pause/{pause}",
                idempotency_key=f"{tid}/{pause}/{event}",
            )
            for tid, pause in sorted(set(recipients))
        ]
        if not signals:
            return
        client = self.require_client()
        await session.flush()
        conn = await session.connection()
        await conn.run_sync(lambda sync: client.send_bulk_in_transaction(sync, signals))
