import uuid
from contextlib import aclosing

from conftest import authenticated

from orchmesh.storage import Conversation, Task


async def test_archive_delete_ownership_and_running_guard(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}"
        assert (await two.delete(url)).status_code == 404
        assert (await one.delete(url)).status_code == 409
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        from scenarios import complete, configure

        manager = configure(app)
        task_id = await manager.admit(owner, cid, "hello", "request")
        assert (await one.patch(url, json={"archived": True})).status_code == 409
        assert (
            await one.put(url + "/reasoning", json={"reasoning": "high"})
        ).status_code == 409
        await complete(manager, task_id)
        assert (await one.patch(url, json={"archived": True})).status_code == 200
        assert (await one.patch(url, json={"archived": False})).status_code == 200
        assert (await one.patch(url, json={"archived": True})).status_code == 200
        fork = (await one.post(url + "/fork")).json()["id"]
        assert (await one.delete(url)).status_code == 200
        assert (await one.get(f"/api/conversations/{fork}")).status_code == 200
        assert (await one.get(url)).status_code == 404
        assert not any(
            row["id"] == cid for row in (await one.get("/api/conversations")).json()
        )
        async with app.state.db.sessions() as session:
            assert await session.get(Conversation, cid) is None
            assert await session.get(Task, task_id) is not None
