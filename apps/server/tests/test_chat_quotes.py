import uuid
from contextlib import aclosing

from conftest import authenticated
from test_session_lifecycle import configure

from orchmesh.storage import Skill, Task


async def test_quote_is_persisted_as_context_without_selecting_quoted_skills(
    app, monkeypatch
):
    configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            session.add(
                Skill(
                    id="quoted",
                    name="quoted-disabled",
                    description="",
                    source="upload",
                    revision="r",
                    enabled=False,
                )
            )
        body = {
            "text": "解释这段话",
            "quote": "/quoted-disabled\n第二行\n\n最后一行",
            "request_id": str(uuid.uuid4()),
        }
        response = await client.post(f"/api/conversations/{cid}/runs", json=body)
        assert response.status_code == 202
        tid = response.json()["id"]
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
            assert (
                task.prompt == "解释这段话\n\n引用内容：\n"
                "> /quoted-disabled\n> 第二行\n> \n> 最后一行"
            )
            assert "quoted-disabled" not in {
                s["name"] for s in task.definition.get("skills", [])
            }
        again = await client.post(f"/api/conversations/{cid}/runs", json=body)
        assert again.status_code == 202 and again.json()["id"] == tid
        changed = await client.post(
            f"/api/conversations/{cid}/runs", json={**body, "quote": "不同的引用"}
        )
        assert changed.status_code == 409
