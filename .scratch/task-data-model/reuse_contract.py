"""Copy to tests/ in an archived apps/server before running pytest."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from orchmesh.platform.coordination import claim, delegate, task_result
from orchmesh.platform.lifecycle import confirm_stop, finish, stop
from orchmesh.storage import Delegation
from sqlalchemy import select
from test_task_coordination import series


async def test_reuse_contract(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, a, b = await series(app, client)
        agent = (await task_result(service, root, a.task_id))["agent_id"]
        work = (agent, "stock by city", "stock")
        first = await delegate(service, a, "create", *work)
        tid = first["task_id"]
        assert await delegate(service, a, "create", *work) == first
        # Even pinning the actual selected version changes the request envelope.
        with pytest.raises(HTTPException) as conflict:
            await delegate(service, b, "pinned", *work, version_id=first["version_id"])
        assert conflict.value.status_code == 409
        with pytest.raises(HTTPException) as reworded:
            await delegate(service, b, "other", agent, "stock by city.", "stock")
        assert reworded.value.status_code == 409
        separate = await delegate(service, b, "new", agent, "stock by city", "next")
        assert separate["task_id"] != tid
        async with service.db.sessions.begin() as session:
            c = await claim(session, tid)
            await finish(session, service, c, "succeeded", {"summary": "in stock"})
        assert (await task_result(service, a, tid))["result"] == "in stock"
        with pytest.raises(HTTPException) as denied:
            await task_result(service, b, tid)
        assert denied.value.status_code == 404
        for call in ("reuse-1", "reuse-2"):
            reused = await delegate(service, b, call, *work)
            assert reused["task_id"] == tid and reused["reused"]
        assert (
            await stop(service, root.owner, root.conversation_id, a.task_id)
            == "cancelling"
        )
        async with service.db.sessions.begin() as session:
            await confirm_stop(session, service, a.task_id)
        for _ in range(2):
            assert (await task_result(service, b, tid))["result"] == "in stock"
        async with service.db.sessions.begin() as session:
            records = (
                await session.scalars(
                    select(Delegation).where(Delegation.target_id == tid)
                )
            ).all()
        assert len(records) == 3
        assert sorted(r.caller_id for r in records if r.collected_at) == sorted(
            [a.task_id, b.task_id]
        )
