"""The only bridge from business transactions to DBOS system tables."""

from collections.abc import Iterable

from dbos import DBOSClient, SendMessage
from dbos import WorkflowStatusString as Workflow
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings

APPLICATION = "orchmesh"
QUEUE = "orchmesh-tasks-v2"
VERSION = "orchmesh-v2.23"

# Unknown future statuses must not pass the offline restore check as completed.
WORKFLOW_FAILURES = frozenset(
    {Workflow.ERROR.value, Workflow.MAX_RECOVERY_ATTEMPTS_EXCEEDED.value}
)
WORKFLOW_TERMINALS = WORKFLOW_FAILURES | {
    Workflow.SUCCESS.value,
    Workflow.CANCELLED.value,
}
ACTIVE_WORKFLOWS = tuple(w.value for w in Workflow if w.value not in WORKFLOW_TERMINALS)


def close_workflow_id(initiator: str, task_id: str | None = None) -> str:
    if not task_id or task_id == initiator:
        return f"close/{initiator}"
    return f"close/{initiator}/{task_id}"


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
