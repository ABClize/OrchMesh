import inspect
import uuid
from contextlib import aclosing
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

from conftest import authenticated
from dbos import DBOS

import orchmesh.platform.engine as engine_module
from orchmesh.config import ModelProfile
from orchmesh.storage import Answer, Conversation, Task


async def test_chat_snapshot_exposes_only_owned_current_pending_questions(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        other = uuid.UUID((await two.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        questions = [
            {"callId": "same-call", "questions": [{"id": "q", "question": "语言？"}]}
        ]
        async with app.state.db.sessions.begin() as session:
            for identifier, root, parent, user, status, created in (
                ("old", "old", None, owner, "completed", "2026-11-03T00:00:00Z"),
                ("root", "root", None, owner, "waiting", "2026-11-04T00:00:00Z"),
                ("child", "root", "root", owner, "waiting", "2026-11-04T00:00:01Z"),
                ("stopped", "root", "root", owner, "stopped", "2026-11-04T00:00:02Z"),
                ("foreign", "root", "root", other, "waiting", "2026-11-04T00:00:03Z"),
            ):
                session.add(
                    Task(
                        id=identifier,
                        root_id=root,
                        parent_id=parent,
                        owner_id=user,
                        request_id=identifier,
                        conversation_id=cid,
                        prompt="acceptance",
                        definition={},
                        status=status,
                        questions=questions,
                        created_at=created,
                    )
                )
        response = await one.get(f"/api/conversations/{cid}")
        assert response.status_code == 200
        snapshot = response.json()
        assert snapshot["run_id"] == "root"
        assert {item["task_id"] for item in snapshot["pending_questions"]} == {
            "root",
            "child",
        }
        assert all(
            item["questions"] == questions for item in snapshot["pending_questions"]
        )
        assert (await two.get(f"/api/conversations/{cid}")).status_code == 404
        async with app.state.db.sessions.begin() as session:
            root = await session.get(Task, "root")
            root.questions = []
        updated = (await one.get(f"/api/conversations/{cid}")).json()
        assert [item["task_id"] for item in updated["pending_questions"]] == ["child"]


async def pending_task(app, client):
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    sid = str(uuid.uuid4())
    questions = [
        {
            "callId": "expired-call",
            "questions": [{"id": "q", "question": "Which language?"}],
            "deadline": datetime.now(UTC).timestamp() * 1000 - 1,
        }
    ]
    async with app.state.db.sessions.begin() as session:
        conversation = await session.get(Conversation, cid)
        conversation.session_id = sid
        session.add(
            Task(
                id="bounded-question",
                owner_id=owner,
                request_id="bounded-question",
                conversation_id=cid,
                root_id="bounded-question",
                session_id=sid,
                session_start_seq=5,
                prompt="question",
                definition={},
                status="waiting",
                questions=questions,
            )
        )
    return owner, cid, sid, questions


async def test_expired_answer_is_rejected_and_not_shown_as_pending(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, cid, _, _ = await pending_task(app, client)
        snapshot = (await client.get(f"/api/conversations/{cid}")).json()
        assert not any(item["questions"] for item in snapshot["pending_questions"])
        response = await client.post(
            "/api/tasks/bounded-question/answers",
            json={
                "call_id": "expired-call",
                "answer": {"answers": [{"id": "q", "selected": [], "custom": "late"}]},
            },
        )
        assert response.status_code == 409
        assert "超时" in response.json()["detail"]
        async with app.state.db.sessions() as session:
            assert await session.get(Answer, "bounded-question:expired-call") is None


async def test_timeout_seals_request_releases_resources_and_allows_normal_message(
    app, monkeypatch
):
    manager = app.state.manager
    monkeypatch.setattr(engine_module, "_engine", manager)
    monkeypatch.setattr(manager.sandboxes, "release", AsyncMock())
    monkeypatch.setattr(manager, "final_events", AsyncMock())
    manager.client = Mock()
    manager.settings.models = [
        ModelProfile(
            key="test",
            name="Test",
            id="test",
            base_url="https://example.invalid/v1",
            api_key="unused-test-key",
        )
    ]
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, sid, questions = await pending_task(app, client)
        result = {
            "phase": "waiting_message",
            "events": [],
            "questions": [],
            "expiredQuestions": questions,
            "endSeqExclusive": 12,
        }
        monkeypatch.setattr(manager, "_run", AsyncMock(return_value=result))
        await manager.run("bounded-question", False, None)
        manager.sandboxes.release.assert_not_awaited()
        assert "bounded-question" not in manager.live
        published = await inspect.unwrap(engine_module.publish)(
            "bounded-question", result
        )
        assert published["phase"] == "waiting_message"
        manager.sandboxes.release.assert_awaited_once_with("bounded-question")
        async with manager.db.sessions() as session:
            old = await session.get(Task, "bounded-question")
            assert old.status == "waiting_message" and old.questions == []
            assert old.session_end_seq == 12 and old.finished_at
            assert old.workspace_cleaned_at
        assert (await client.get(f"/api/conversations/{cid}")).json()[
            "status"
        ] == "waiting_message"
        next_id = await manager.admit(owner, cid, "现在回复：中文", "normal-reply")
        assert (
            await manager.admit(owner, cid, "现在回复：中文", "normal-reply") == next_id
        )
        async with manager.db.sessions() as session:
            next_task = await session.get(Task, next_id)
            assert next_task.session_id == sid and next_task.id != "bounded-question"


async def test_accepted_answer_wins_timeout_publication_race(app, monkeypatch):
    manager = app.state.manager
    monkeypatch.setattr(engine_module, "_engine", manager)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, _, questions = await pending_task(app, client)
        answer = {
            "answers": [
                {"id": "q", "selected": [], "custom": "accepted before deadline"}
            ]
        }
        async with manager.db.sessions.begin() as session:
            session.add(
                Answer(
                    id="bounded-question:expired-call",
                    task_id="bounded-question",
                    call_id="expired-call",
                    answer=answer,
                )
            )
        result = await inspect.unwrap(engine_module.publish)(
            "bounded-question",
            {
                "phase": "waiting_message",
                "events": [],
                "questions": [],
                "expiredQuestions": questions,
                "endSeqExclusive": 12,
            },
        )
        assert result == {
            "phase": "question",
            "resumeAnswer": {"call_id": "expired-call", "answer": answer},
        }
        async with manager.db.sessions() as session:
            task = await session.get(Task, "bounded-question")
            assert task.status == "waiting" and task.session_end_seq is None


async def test_workflow_ends_on_timeout_and_uses_durable_deadline_after_interruption(
    monkeypatch,
):
    run = AsyncMock(
        side_effect=[
            {
                "phase": "question",
                "questionDeadline": datetime.now(UTC).timestamp() * 1000 + 1000,
            },
            {"phase": "waiting_message"},
        ]
    )
    monkeypatch.setattr(engine_module, "run_session", run)
    monkeypatch.setattr(engine_module, "publish", AsyncMock(return_value={}))
    receive = AsyncMock(return_value=None)
    monkeypatch.setattr(DBOS, "recv_async", receive)
    await inspect.unwrap(engine_module.execute_task)("task")
    assert 0 <= receive.call_args.kwargs["timeout_seconds"] <= 1
    receive.assert_awaited_once()
    assert run.await_args_list[1].args == ("task", True, {"timeout": True})
