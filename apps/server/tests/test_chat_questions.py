"""HTTP visibility, deadlines and stale answering across model turns."""

from contextlib import aclosing
from datetime import timedelta

from conftest import authenticated
from test_task_coordination import answer_for, question, series

from orchmesh.platform.lifecycle import advance
from orchmesh.platform.pauses import pause
from orchmesh.storage import PendingAction, now_utc


async def test_chat_snapshot_exposes_only_owned_current_pending_questions(app):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root, child = await series(app, client, 1)
        url = f"/api/conversations/{root.conversation_id}"
        answer = f"/api/tasks/{child.task_id}/answers"
        begin = service.db.sessions.begin
        async with begin() as session:
            pid = await pause(session, child, [question()])
        snapshot = (await client.get(url)).json()
        assert snapshot["status"] == "running" and snapshot["run_id"] == root.task_id
        [prompt] = snapshot["pending_questions"]
        assert (
            prompt["task_id"] == child.task_id and prompt["parent_id"] == root.task_id
        )
        [item] = prompt["questions"]
        assert item["pauseId"] == pid and item["callId"] == "ask"
        assert item["questions"][0]["id"] == "地区" and item["deadline"]
        assert (await other.get(url)).status_code == 404
        assert (await other.post(answer, json=answer_for(pid))).status_code == 404
        assert (
            await client.post(answer, json={**answer_for(pid), "call_id": "other"})
        ).status_code == 409
        for choices in ([], ["华东", "华南"], ["华东", "华东"]):
            data = answer_for(pid)
            data["answer"]["answers"][0]["selected"] = choices
            assert (await client.post(answer, json=data)).status_code == 422
        assert (await client.post(answer, json=answer_for(pid))).status_code == 200
        assert not (await client.get(url)).json()["pending_questions"]
        async with begin() as session:
            resume = await advance(session, service, child.task_id, pid)
            later = await pause(session, resume.token, [question()])
        # Same model call id on a different turn is a different question.
        assert later != pid
        assert (await client.post(answer, json=answer_for(pid))).status_code == 200
        [remaining] = (await client.get(url)).json()["pending_questions"]
        assert remaining["questions"][0]["pauseId"] == later
        assert (
            await client.post(answer, json=answer_for(later, "华南"))
        ).status_code == 200
        assert service.client.send_bulk_in_transaction.call_count == 2


async def test_expired_answer_rejected_and_new_run_admitted_only_after_publication(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        url = f"/api/conversations/{root.conversation_id}"
        data = {"text": "continue", "request_id": "next"}
        async with service.db.sessions.begin() as session:
            pid = await pause(session, root, [question()], question_timeout=-1)
        assert not (await client.get(url)).json()["pending_questions"]
        assert (
            await client.post(
                f"/api/tasks/{root.task_id}/answers", json=answer_for(pid)
            )
        ).status_code == 409
        assert (await client.post(url + "/runs", json=data)).status_code == 409
        async with service.db.sessions.begin() as session:
            assert await advance(session, service, root.task_id, pid) is None
        assert (await client.get(url)).json()["status"] == "expired"
        assert (await client.post(url + "/runs", json=data)).status_code == 202


async def test_accepted_answer_wins_timeout_publication_race(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        async with service.db.sessions.begin() as session:
            pid = await pause(session, root, [question()], question_timeout=120)
        async with service.db.sessions.begin() as session:
            remaining = await advance(session, service, root.task_id, pid)
            assert 0 < remaining.timeout <= 120
        assert (
            await client.post(
                f"/api/tasks/{root.task_id}/answers", json=answer_for(pid)
            )
        ).status_code == 200
        async with service.db.sessions.begin() as session:
            row = await session.get(PendingAction, (root.task_id, pid, "ask"))
            row.deadline = now_utc() - timedelta(seconds=10)
        async with service.db.sessions.begin() as session:
            reply = await advance(session, service, root.task_id, pid)
            assert reply.results == {"ask": {"地区": ["华东"]}}
