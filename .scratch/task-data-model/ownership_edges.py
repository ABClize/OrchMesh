"""Copy into tests/ in a temporary archive. Only mutate the disposable fixture.

The first two tests deliberately simulate incomplete redesigns, not production paths.
"""

from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from orchmesh.platform.coordination import (
    claim,
    delegate,
    locked_task,
    task_result,
)
from orchmesh.platform.lifecycle import advance, confirm_stop, finish, stop
from orchmesh.platform.pauses import Action, pause
from orchmesh.storage import PendingAction, now_utc
from test_task_coordination import series


async def common(app, client):
    svc, root, a, b = await series(app, client)
    agent = (await task_result(svc, root, a.task_id))["agent_id"]
    return svc, root, a, b, (agent, "stock by city", "stock")


async def test_skipping_child_alone_breaks_finalization(app):
    async with aclosing(await authenticated(app)) as client:
        svc, root, a, b, work = await common(app, client)
        c = (await delegate(svc, a, "create", *work))["task_id"]
        assert (await delegate(svc, b, "reuse", *work))["task_id"] == c
        begin = svc.db.sessions.begin
        async with begin() as session:
            # Simulate a stop plan omitting the shared target, leaving the edge intact.
            actor = await locked_task(session, a.task_id, root.owner)
            actor.stop_requested_at = now_utc()
            actor.writer_epoch += 1
        with pytest.raises(ValueError, match="Active children cannot be orphaned"):
            async with begin() as session:
                await confirm_stop(session, svc, a.task_id)


@pytest.mark.parametrize("early", [False, True])
async def test_reparenting_alone_misses_an_existing_join(app, early):
    async with aclosing(await authenticated(app)) as client:
        svc, root, a, b, work = await common(app, client)
        begin = svc.db.sessions.begin
        if early:
            c = (await delegate(svc, a, "create", *work))["task_id"]
        async with begin() as session:
            pid = await finish(
                session, svc, root, "succeeded", {"summary": "candidate"}
            )
            assert pid
        if not early:
            c = (await delegate(svc, a, "create", *work))["task_id"]
        assert (await delegate(svc, b, "reuse", *work))["task_id"] == c
        async with begin() as session:
            await pause(
                session, b, [Action("w", "wait", {"task_ids": [c], "mode": "all"})]
            )
            # Fault injection: a naive adoption on cross-branch reuse.
            child = await locked_task(session, c, root.owner)
            child.parent_id = root.task_id
        for branch in (a, b):
            await stop(svc, root.owner, root.conversation_id, branch.task_id)
            async with begin() as session:
                await confirm_stop(session, svc, branch.task_id)
        async with begin() as session:
            join = await session.get(PendingAction, (root.task_id, pid, "finish"))
            assert set(join.depends_on) == {a.task_id, b.task_id}
            assert join.resolved_at is not None
        with pytest.raises(ValueError, match="Active children cannot be orphaned"):
            async with begin() as session:
                await advance(session, svc, root.task_id, pid)


async def test_late_reuse_recovers_reference_but_does_not_restart_or_transfer_retry(
    app,
):
    async with aclosing(await authenticated(app)) as client:
        svc, root, a, b, work = await common(app, client)
        c = (await delegate(svc, a, "create", *work))["task_id"]
        await stop(svc, root.owner, root.conversation_id, a.task_id)
        reply = await delegate(svc, b, "late", *work)
        assert reply["task_id"] == c and reply["reused"]
        assert (await task_result(svc, b, c))["status"] == "cancelling"
        async with svc.db.sessions.begin() as session:
            await confirm_stop(session, svc, c)
            await confirm_stop(session, svc, a.task_id)
        assert (await task_result(svc, b, c))["status"] == "cancelled"
        assert await delegate(svc, b, "late", *work) == reply
        for task in (b, root):
            with pytest.raises(HTTPException) as denied:
                await delegate(svc, task, "redo", work[0], work[1], "new", retry_of=c)
            assert denied.value.status_code == 409
        # A new key without retry_of denotes another assignment in this clean case.
        fresh = await delegate(svc, b, "fresh", work[0], work[1], "new")
        assert fresh["task_id"] != c and not fresh["reused"]


async def test_observation_can_wake_without_authorizing_collection(app):
    async with aclosing(await authenticated(app)) as client:
        svc, root, a, b, work = await common(app, client)
        c = (await delegate(svc, a, "create", *work))["task_id"]
        async with svc.db.sessions.begin() as session:
            token = await claim(session, c)
            pid = await pause(
                session, b, [Action("w", "wait", {"task_ids": [c], "mode": "all"})]
            )
        async with svc.db.sessions.begin() as session:
            await finish(session, svc, token, "succeeded", {"summary": "stock"})
        async with svc.db.sessions.begin() as session:
            resume = await advance(session, svc, b.task_id, pid)
            assert resume.results["w"]["tasks"][0]["status"] == "succeeded"
        with pytest.raises(HTTPException) as denied:
            await task_result(svc, resume.token, c)
        assert denied.value.status_code == 404
