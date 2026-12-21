"""Only the creator owns stop. Waiting never grants access to another tree."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from test_task_coordination import series

from orchmesh.platform.coordination import delegate, task_result, task_statuses
from orchmesh.platform.lifecycle import Wait, advance, confirm_stop, finish
from orchmesh.platform.pauses import Action, pause
from orchmesh.storage import Task


async def test_result_requires_explicit_owned_terminal_read(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        before = await task_result(service, root, child.task_id)
        assert before["status"] == "running" and "result" not in before
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                child,
                "succeeded",
                {"summary": "final", "private": "hidden"},
            )
        assert "final" not in str(await task_statuses(service, root))
        after = await task_result(service, root, child.task_id)
        assert after["result"] == "final" and "hidden" not in str(after)
        assert not ({"prompt", "messages", "model", "inputs"} & after.keys())
        new_cid = (await client.post("/api/conversations")).json()["id"]
        foreign = await service.admit(root.owner, new_cid, "Separate", "other")
        with pytest.raises(HTTPException) as err:
            await task_result(service, root, foreign)
        assert err.value.status_code == 404
        async with service.db.sessions.begin() as session:
            p = await pause(
                session,
                root,
                [
                    Action(
                        "read",
                        "wait",
                        {"task_ids": [child.task_id, foreign], "mode": "any"},
                    )
                ],
            )
        async with service.db.sessions.begin() as session:
            results = (await advance(session, service, root.task_id, p)).results
            assert set(results["read"]) == {"error"}


async def test_parent_terminal_publication_waits_for_all_owned_children(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        begin = service.db.sessions.begin
        async with begin() as session:
            joined = await finish(
                session, service, root, "succeeded", {"summary": "finished"}
            )
        async with begin() as session:
            assert (await session.get(Task, root.task_id)).resolution is None
            await finish(session, service, left, "succeeded", {"summary": "partial"})
        async with begin() as session:
            assert isinstance(
                await advance(session, service, root.task_id, joined), Wait
            )
            await finish(session, service, right, "failed", {"error": "failed"})
        service.client.send_bulk_in_transaction.assert_called_once()
        async with begin() as session:
            assert await advance(session, service, root.task_id, joined) is None
            task = await session.get(Task, root.task_id)
            assert (
                task.status == "succeeded" and task.resolution["summary"] == "finished"
            )


async def test_parent_failure_stops_active_descendants_and_publishes_original_failure(
    app,
):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        begin = service.db.sessions.begin
        async with begin() as session:
            pid = await finish(session, service, root, "failed", {"error": "provider"})
        async with begin() as session:
            assert (await session.get(Task, child.task_id)).status == "cancelling"
            assert (await session.get(Task, root.task_id)).status == "waiting"
            await confirm_stop(session, service, child.task_id)
        async with begin() as session:
            await advance(session, service, root.task_id, pid)
            row = await session.get(Task, root.task_id)
            assert row.status == "failed" and row.error == "provider"


async def test_retry_is_explicit_and_limited_to_failed_work_of_caller(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        agent = (await task_result(service, root, left.task_id))["agent_id"]
        args = (agent, "补齐报价", "new-key")

        async def redo(token):
            return await delegate(service, token, "retry", *args, retry_of=left.task_id)

        with pytest.raises(HTTPException):
            await redo(root)
        async with service.db.sessions.begin() as session:
            await finish(session, service, left, "failed", {"error": "gone"})
        with pytest.raises(HTTPException):
            await redo(right)
        new = await redo(root)
        assert new["task_id"] != left.task_id and await redo(root) == new
        async with service.db.sessions() as session:
            assert (
                await session.get(Task, new["task_id"])
            ).inputs.retry_of == left.task_id


async def test_only_callers_can_collect_or_forward_a_delivery(app):
    import hashlib

    from orchmesh.storage import Artifact

    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        agent = (await task_result(service, root, left.task_id))["agent_id"]
        path = service.settings.data_dir / "result.txt"
        path.write_bytes(b"one")
        async with service.db.sessions.begin() as session:
            await finish(
                session, service, left, "succeeded", {"summary": "private result"}
            )
            session.add(
                Artifact(
                    id="delivery",
                    owner_id=root.owner,
                    conversation_id=root.conversation_id,
                    task_id=left.task_id,
                    name="result.txt",
                    path=str(path),
                    size=3,
                    digest=hashlib.sha256(b"one").hexdigest(),
                )
            )

        async def forward(caller):
            return await delegate(
                service,
                caller,
                "forward",
                agent,
                "audit",
                "audit",
                input_ids=["delivery"],
            )

        # Waiting on the same root, knowing the id and having collaboration rights
        # do not confer access. Even the author must first collect the result.
        with pytest.raises(HTTPException):
            await task_result(service, right, left.task_id)
        with pytest.raises(HTTPException):
            await forward(right)
        with pytest.raises(HTTPException):
            await forward(root)
        collected = await task_result(service, root, left.task_id)
        assert collected["artifacts"][0]["input_path"] == "/inputs/delivery/result.txt"
        assert await task_result(service, root, left.task_id) == collected
        saved = await forward(root)
        # A second caller must have its own grant, even on an identical reuse.
        with pytest.raises(HTTPException):
            await forward(right)
        consent = await delegate(service, right, "reuse", agent, "查价格 0", "price-0")
        assert consent["reused"] and consent["task_id"] == left.task_id
        assert (await task_result(service, right, left.task_id))[
            "result"
        ] == "private result"
        assert (await forward(right))["task_id"] == saved["task_id"]


@pytest.mark.parametrize("acknowledged", [True, False])
async def test_a_new_assignment_cannot_silently_retry_an_unknown_result(
    app, acknowledged
):
    from orchmesh.platform.operations import intent
    from orchmesh.storage import Operation

    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, child.task_id)
            agent = task.agent_id
            await intent(session, task, "ticket", "mcp__package__send", {"id": 21})
            if acknowledged:
                await session.flush()
                op = await session.get(Operation, (task.id, "ticket"))
                op.receipt = {"acknowledged": True, "result": {"unknown": True}}
            await finish(session, service, child, "failed", {"error": "disconnected"})
        for text, retry in (("查价格 0", None), ("Retry the job", child.task_id)):
            with pytest.raises(HTTPException) as exc:
                await delegate(
                    service, root, "again", agent, text, "new", retry_of=retry
                )
            assert exc.value.status_code == 409
            assert "核实" in exc.value.detail
        # Reviewing other work is still legitimate.
        assert await delegate(
            service, root, "independent", agent, "核对其他凭证", "check"
        )


async def test_remote_guard_is_scoped_to_the_same_connection_and_arguments(app):
    from orchmesh.platform.operations import intent, record

    async with aclosing(await authenticated(app)) as client:
        service, _, left, right = await series(app, client)
        tool, args = "mcp__journal__post", {"order": "42"}

        async def submit(token, grant, key, data):
            async with service.db.sessions.begin() as session:
                actor = await session.get(Task, token.task_id)
                actor.inputs.execution_spec = {
                    **actor.inputs.execution_spec,
                    "mcps": [{"id": grant, "name": "journal"}],
                }
                return await intent(
                    session, actor, key, tool, data, connection="journal"
                )

        assert await submit(left, "first", "original", args) is None
        denied = await submit(right, "first", "copy", args)
        assert denied["result"]["error"] == "UNCONFIRMED_OPERATION"
        assert await submit(right, "second", "other", args) is None
        await record(service, right, "other", tool, args, {"done": True})
        other = {"order": "43"}
        assert await submit(right, "first", "independent", other) is None
        await record(service, right, "independent", tool, other, {"done": True})
        await record(service, left, "original", tool, args, {"done": True})
        assert await submit(right, "first", "later", args) is None
