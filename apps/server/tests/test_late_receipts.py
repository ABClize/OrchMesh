"""A user's decision settles a call. Evidence may still arrive for the operation."""

from contextlib import aclosing
from datetime import timedelta

import pytest
from conftest import authenticated
from scenarios import admit, configure, start, task_row
from test_task_coordination import question

from orchmesh.platform.coordination import authorized
from orchmesh.platform.lifecycle import advance, confirm_stop, stop
from orchmesh.platform.operations import (
    before_write,
    begin_effect,
    outstanding,
    record_evidence,
    remote_conflict,
    unconfirmed_tasks,
    unknown_result,
)
from orchmesh.platform.pauses import Action, pause
from orchmesh.platform.views import operation_notices
from orchmesh.storage import Operation, PendingAction, Task, now_utc

TOOL = "mcp__journal__post"
ARGS = {"order": "42"}
FACT = {"reference": "ticket-42"}
REVIEW = Action("submit", "review", {"tool": TOOL, "operation_id": "op"})


async def reviewed_task(service, client, *others):
    _, _, tid = await admit(service, client)
    token = await start(service, tid)
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        task.inputs.execution_spec = {
            **task.inputs.execution_spec,
            "mcps": [{"id": "bound", "name": "journal"}],
        }
        assert await begin_effect(session, task, "op", TOOL, ARGS) is None
        pid = await pause(session, token, [REVIEW, *others])
    return token, pid


async def test_acknowledgment_frees_slot_but_fixes_result_before_late_evidence(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        token, pid = await reviewed_task(service, client)
        tid = token.task_id
        body = {
            "pause_id": pid,
            "call_id": REVIEW.call_id,
            "answer": {"kind": "review", "acknowledge": True},
        }
        url = f"/api/tasks/{tid}/answers"
        assert (await client.post(url, json=body)).is_success
        begin = service.db.sessions.begin
        async with begin() as session:
            op = await session.get(Operation, (tid, "op"))
            assert op.acknowledged_at and op.receipt is None
            (notice,) = await operation_notices(
                session, token.owner, token.conversation_id
            )
            assert notice.acknowledged and notice.operation_id == "op"
            assert await outstanding(session, tid) is None
            resumed = await advance(session, service, tid, pid)
            assert resumed.results[REVIEW.call_id] == unknown_result()
            task = await authorized(session, resumed.token)
            assert await session.scalar(unconfirmed_tasks(task)) == tid
            assert (
                await begin_effect(session, task, "next", TOOL, {"order": "43"}) is None
            )

        # Even the new writer may not issue a receipt for the previous epoch.
        for actor, args in ((resumed.token, ARGS), (token, {"order": "43"})):
            with pytest.raises(ValueError):
                await record_evidence(service, actor, "op", TOOL, args, FACT)
        for value in (FACT, {"reference": "ignored duplicate"}):
            assert (
                await record_evidence(service, token, "op", TOOL, ARGS, value)
                == unknown_result()
            )
        assert (await client.post(url, json=body)).is_success
        service.client.send_bulk_in_transaction.assert_called_once()

        async with begin() as session:
            op = await session.get(Operation, (tid, "op"))
            assert op.acknowledged_at and op.receipt == {"result": FACT}
            assert await outstanding(session, tid) == TOOL
            assert not await operation_notices(
                session, token.owner, token.conversation_id
            )
            pending = await session.get(PendingAction, (tid, pid, REVIEW.call_id))
            assert pending.resolution["result"] == unknown_result()
            assert await before_write(session, tid, "op", TOOL, ARGS) == {
                "result": unknown_result()
            }
            with pytest.raises(ValueError, match="identity conflict"):
                await before_write(session, tid, "op", TOOL, {"order": "43"})
        await record_evidence(
            service, resumed.token, "next", TOOL, {"order": "43"}, {"ok": True}
        )
        async with begin() as session:
            task = await authorized(session, resumed.token)
            assert await session.scalar(unconfirmed_tasks(task)) is None
            blocked = await begin_effect(session, task, "fresh", TOOL, ARGS)
            assert blocked["result"]["error"] == "UNCONFIRMED_OPERATION"
            assert blocked["result"]["operation_id"] == "op"
            # A renamed connection and a new caller do not grant a resend.
            other = task_row(
                token.owner,
                token.conversation_id,
                mcps=[{"id": "bound", "name": "renamed"}],
            )
            assert await remote_conflict(
                session, other, "post", "mcp__renamed__post", ARGS
            )


@pytest.mark.parametrize("outcome", ["cancelled", "expired"])
async def test_late_evidence_cannot_reopen_a_closed_batch(app, outcome):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        token, pid = await reviewed_task(service, client, question())
        tid = token.task_id
        begin = service.db.sessions.begin
        if outcome == "cancelled":
            await stop(service, token.owner, token.conversation_id, tid)
            async with begin() as session:
                await confirm_stop(session, service, tid)
        else:
            async with begin() as session:
                row = await session.get(PendingAction, (tid, pid, "ask"))
                row.deadline = now_utc() - timedelta(seconds=1)
            async with begin() as session:
                assert await advance(session, service, tid, pid) is None

        async with begin() as session:
            task = await session.get(Task, tid)
            assert task.outcome == outcome
            assert await session.scalar(unconfirmed_tasks(task)) == tid
            (notice,) = await operation_notices(
                session, token.owner, token.conversation_id
            )
            assert not notice.acknowledged and notice.operation_id == "op"
            row = await session.get(PendingAction, (tid, pid, REVIEW.call_id))
            closed = row.resolution
            assert row.resolved_at and closed
        service.client.send_bulk_in_transaction.reset_mock()
        assert await record_evidence(service, token, "op", TOOL, ARGS, FACT) == FACT
        service.client.send_bulk_in_transaction.assert_not_called()
        async with begin() as session:
            task = await session.get(Task, tid)
            assert task.outcome == outcome and task.pause_id is None
            assert await session.scalar(unconfirmed_tasks(task)) is None
            assert not await operation_notices(
                session, token.owner, token.conversation_id
            )
            op = await session.get(Operation, (tid, "op"))
            assert op.acknowledged_at is None and op.receipt == {"result": FACT}
            row = await session.get(PendingAction, (tid, pid, REVIEW.call_id))
            assert row.resolution == closed
