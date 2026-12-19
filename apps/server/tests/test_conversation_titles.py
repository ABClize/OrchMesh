import uuid
from contextlib import aclosing
from unittest.mock import Mock

import pytest
from conftest import authenticated
from sqlalchemy import select

from orchmesh.config import ModelProfile
from orchmesh.storage import Conversation, Task


def configure_admission(app):
    manager = app.state.manager
    manager.settings.models = [
        ModelProfile(
            key="test",
            name="Test model",
            id="test-model",
            base_url="https://example.com/v1",
            api_key="test-key",
            reasoning_efforts={},
        )
    ]
    manager.client = Mock()
    return manager


async def title_for(client, identifier):
    return next(
        row["title"]
        for row in (await client.get("/api/conversations")).json()
        if row["id"] == identifier
    )


@pytest.mark.parametrize(
    ("message", "title"),
    [
        ("  整理\n销售\t报表\u3000并分析  趋势  ", "整理 销售 报表 并分析 趋势"),
        ("🙂" * 40, "🙂" * 40),
        ("项目计划" * 20 + "\n开始", ("项目计划" * 20)[:39] + "…"),
        ("🙂" * 41, "🙂" * 39 + "…"),
    ],
)
async def test_first_accepted_message_names_conversation_once(app, message, title):
    manager = configure_admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        payload = {"text": message, "request_id": "first-message"}
        first = await client.post(url, json=payload)
        assert first.status_code == 202
        assert await title_for(client, cid) == title

        retry = await client.post(url, json=payload)
        assert retry.status_code == 202
        assert retry.json() == first.json()
        assert manager.client.enqueue_in_transaction.call_count == 1
        assert await title_for(client, cid) == title

        conflict = await client.post(url, json={**payload, "text": "另一条内容"})
        assert conflict.status_code == 409
        active = await client.post(
            url, json={"text": "已有任务正在执行", "request_id": "while-active"}
        )
        assert active.status_code == 409
        assert await title_for(client, cid) == title

        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, str(first.json()["id"]))
            from orchmesh.storage import now_utc

            task.outcome = "failed"
            task.finished_at = now_utc()
            task.resolution = {"error": "test"}
        # Even if the title is changed back to the default, a later message
        # must not rename a conversation which already has task history.
        assert (
            await client.patch(f"/api/conversations/{cid}", json={"title": "新对话"})
        ).status_code == 200
        next_message = await client.post(
            url, json={"text": "不要用后续消息改名", "request_id": "second-message"}
        )
        assert next_message.status_code == 202
        assert await title_for(client, cid) == "新对话"


async def test_custom_title_survives_first_message_and_retry(app):
    configure_admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}"
        assert (
            await client.patch(url, json={"title": "销售分析 · 我的标题"})
        ).status_code == 200
        payload = {"text": "分析本月销售额", "request_id": "custom-title"}
        assert (await client.post(url + "/runs", json=payload)).status_code == 202
        assert (await client.post(url + "/runs", json=payload)).status_code == 202
        assert await title_for(client, cid) == "销售分析 · 我的标题"
        assert (
            await client.patch(url, json={"title": "发送后修改的标题"})
        ).status_code == 200
        assert (await client.post(url + "/runs", json=payload)).status_code == 202
        assert await title_for(client, cid) == "发送后修改的标题"


async def test_rejected_messages_do_not_name_conversation(app):
    manager = configure_admission(app)
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        assert (
            await two.post(url, json={"text": "他人的消息", "request_id": "foreign"})
        ).status_code == 404
        assert (
            await one.post(url, json={"text": " \n\t ", "request_id": "blank"})
        ).status_code == 422
        assert (
            await one.patch(f"/api/conversations/{cid}", json={"archived": True})
        ).status_code == 200
        assert (
            await one.post(url, json={"text": "归档后发送", "request_id": "archived"})
        ).status_code == 409
        assert (
            await one.patch(f"/api/conversations/{cid}", json={"archived": False})
        ).status_code == 200
        async with app.state.db.sessions.begin() as session:
            conversation = await session.get(Conversation, cid)
            conversation.model_id = "missing-model"
        assert (
            await one.post(
                url, json={"text": "模型无效", "request_id": "invalid-model"}
            )
        ).status_code == 422
        assert await title_for(one, cid) == "新对话"
        assert manager.client.enqueue_in_transaction.call_count == 0
        async with app.state.db.sessions() as session:
            assert await session.scalar(select(Task.id)) is None


async def test_enqueue_failure_rolls_back_title_with_task(app):
    manager = configure_admission(app)
    manager.client.enqueue_in_transaction.side_effect = RuntimeError("enqueue failed")
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        with pytest.raises(RuntimeError, match="enqueue failed"):
            await manager.admit(owner, cid, "这次提交应该回滚", "rejected")
        assert await title_for(client, cid) == "新对话"
        async with app.state.db.sessions() as session:
            assert await session.scalar(select(Task.id)) is None
