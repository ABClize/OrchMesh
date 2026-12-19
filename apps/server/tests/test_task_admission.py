from contextlib import aclosing
from unittest.mock import Mock

import pytest
from conftest import authenticated
from test_chat_questions import pending_task

from orchmesh.storage import Task


async def test_answer_and_wakeup_rollback_allow_a_different_retry(app):
    client = await authenticated(app)
    dispatcher = app.state.manager.client = Mock()
    async with aclosing(client):
        await pending_task(app, client)
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, "bounded-question")
            task.questions = [{**task.questions[0], "deadline": None}]

        async def answer(value):
            return await client.post(
                "/api/tasks/bounded-question/answers",
                json={
                    "call_id": "expired-call",
                    "answer": {"answers": [{"id": "q", "custom": value}]},
                },
            )

        dispatcher.send_in_transaction.side_effect = RuntimeError("dispatch offline")
        with pytest.raises(RuntimeError, match="dispatch offline"):
            await answer("A")
        dispatcher.send_in_transaction.side_effect = None
        assert (await answer("B")).status_code == 200
        assert (await answer("B")).status_code == 200
        assert (await answer("A")).status_code == 409
        assert dispatcher.send_in_transaction.call_count == 2
