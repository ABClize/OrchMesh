import uuid
from contextlib import aclosing
from datetime import UTC, datetime

from conftest import authenticated
from scenarios import task_row

from orchmesh.storage import Conversation


async def test_history_orders_by_newest_owned_root_request_not_delegation(app):
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])

        def day(n):
            return datetime(2026, 1, n, tzinfo=UTC)

        async with app.state.db.sessions.begin() as session:
            for n, cid in enumerate(["continued", "recent", "empty"], start=1):
                session.add(
                    Conversation(id=cid, user_id=owner, created_at=day(n).isoformat())
                )
            root = task_row(owner, "recent", created=day(4))
            session.add_all(
                [
                    Conversation(
                        id="import", user_id=owner, created_at="2026-01-04 18:00:00+00"
                    ),
                    task_row(owner, "continued", created=day(1)),
                    root,
                    task_row(owner, "continued", created=day(5)),
                    task_row(
                        owner, "recent", root=root.id, parent=root.id, created=day(6)
                    ),
                    task_row(uuid.uuid4(), "empty", created=day(7)),
                ]
            )
        history = (await client.get("/api/conversations")).json()
        assert [row["id"] for row in history] == [
            "continued",
            "import",
            "recent",
            "empty",
        ]
        assert history[0]["created_at"] == day(1).isoformat()


async def test_search_returns_only_ids_for_owned_visible_chat_text(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        other = uuid.UUID((await two.get("/api/me")).json()["id"])
        root = task_row(owner, "work", prompt="春季订单", outcome=None)
        root.inputs.request_body["quote"] = "引用原文"
        app.state.manager.live[root.id] = [
            {"role": "user", "content": [{"type": "text", "text": "内部追加"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "报价 ABC_90%"},
                    {
                        "type": "tool-call",
                        "toolCallId": "tool",
                        "toolName": "read",
                        "args": {"p": "内部参数"},
                        "result": "内部回执",
                    },
                ],
            },
        ]
        async with app.state.db.sessions.begin() as session:
            session.add_all(
                [
                    Conversation(id="work", user_id=owner, title="成品清单"),
                    Conversation(id="other", user_id=other, title="春季订单"),
                    Conversation(
                        id="frozen",
                        user_id=owner,
                        archived=True,
                        legacy_messages=[
                            {
                                "role": "assistant",
                                "content": [
                                    {"type": "text", "text": "旧版报价"},
                                    {"type": "reasoning", "text": "内部思考"},
                                ],
                            },
                        ],
                    ),
                    root,
                    task_row(
                        owner, "work", root=root.id, parent=root.id, prompt="内部委派"
                    ),
                    task_row(other, "work", prompt="内部越权"),
                    task_row(owner, "deleted", prompt="内部删除"),
                ]
            )

        async def search(client, query, archived=False):
            response = await client.post(
                "/api/conversations/search", json={"query": query, "archived": archived}
            )
            assert response.status_code == 200, response.text
            return response.json()

        for phrase in ("成品", "订单", "引用原文", " abc_90% "):
            assert await search(one, phrase) == ["work"]
        assert await search(one, "旧版") == []
        assert await search(one, "报价", archived=True) == ["frozen"]
        assert await search(one, "内部") == []
        assert await search(one, "内部", archived=True) == []
        assert await search(two, "订单") == ["other"]
        assert await search(two, "报价") == []
