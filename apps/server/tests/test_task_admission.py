from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import configure
from sqlalchemy import func, select
from test_task_coordination import answer_for, published, question, series

from orchmesh.platform.coordination import delegate
from orchmesh.platform.pauses import pause
from orchmesh.storage import (
    Conversation,
    Delegation,
    Operation,
    PendingAction,
    Task,
    TaskInput,
)


async def test_failed_admission_rolls_back_entire_request_including_title(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        post = manager.client.enqueue_in_transaction
        post.side_effect = RuntimeError("DBOS")
        failed = await client.post(url, json={"request_id": "key", "text": "first"})
        assert failed.status_code == 500 and "DBOS" not in failed.text
        assert post.call_count == 1
        async with manager.db.sessions() as session:
            for model in Task, TaskInput:
                assert (
                    await session.scalar(select(func.count()).select_from(model)) == 0
                )
            assert (await session.get(Conversation, cid)).title == "新对话"
        post.side_effect = None
        assert (
            await client.post(url, json={"request_id": "key", "text": "second"})
        ).status_code == 202


async def test_failed_delegation_rolls_back_task_assignment_and_receipt(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        agent = await published(service, root.owner)
        post = service.client.enqueue_in_transaction
        post.side_effect = RuntimeError("unavailable")
        with pytest.raises(RuntimeError, match="unavailable"):
            await delegate(service, root, "call", agent, "first", delivery="report")
        async with service.db.sessions() as session:
            for model, n in [
                (Task, 1),
                (TaskInput, 1),
                (Delegation, 0),
                (Operation, 0),
            ]:
                assert (
                    await session.scalar(select(func.count()).select_from(model)) == n
                )
        post.side_effect = None
        assert not (
            await delegate(service, root, "call", agent, "second", delivery="report")
        )["reused"]


async def test_answer_and_wakeup_rollback_allow_a_different_retry(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        async with service.db.sessions.begin() as session:
            pid = await pause(session, root, [question()])
        url = f"/api/tasks/{root.task_id}/answers"
        send = service.client.send_bulk_in_transaction
        send.side_effect = RuntimeError("unavailable")
        failed = await client.post(url, json=answer_for(pid))
        assert failed.status_code == 500 and "unavailable" not in failed.text
        assert send.call_count == 1
        async with service.db.sessions() as session:
            row = await session.get(PendingAction, (root.task_id, pid, "ask"))
            assert row.resolution is None and row.resolved_at is None
        send.side_effect = None
        assert (await client.post(url, json=answer_for(pid, "华南"))).status_code == 200
        assert (await client.post(url, json=answer_for(pid))).status_code == 409


async def test_failed_stop_does_not_revoke_writers_until_commit(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        url = f"/api/conversations/{root.conversation_id}/stop"
        data = {"task_id": root.task_id}
        post = service.client.enqueue_in_transaction
        post.side_effect = RuntimeError("unavailable")
        before = post.call_count
        failed = await client.post(url, json=data)
        assert failed.status_code == 500 and "unavailable" not in failed.text
        assert post.call_count == before + 1
        async with service.db.sessions() as session:
            for token in root, child:
                token.verify(await session.get(Task, token.task_id))
        post.side_effect = None
        post.reset_mock()
        for _ in range(2):
            assert (await client.post(url, json=data)).json()["status"] == "cancelling"
        post.assert_called_once()
        assert post.call_args.args[-3:] == (
            root.task_id,
            {child.task_id: {}},
            [root.task_id, child.task_id],
        )
