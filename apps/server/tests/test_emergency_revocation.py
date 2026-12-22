"""Revoking a live grant must fence the affected work before returning."""

import uuid
from contextlib import aclosing

from conftest import authenticated
from scenarios import configure, start
from test_agent_mcp import authorize_mcp, connection, publish_trial
from test_platform import DEFINITION


async def state(client, cid):
    return (
        (await client.get(f"/api/conversations/{cid}"))
        .raise_for_status()
        .json()["status"]
    )


async def test_revoke_and_stop_is_atomic_and_scoped_to_current_grant(app):
    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as caller,
    ):
        owner = uuid.UUID((await author.get("/api/me")).json()["id"])
        uid = uuid.UUID((await caller.get("/api/me")).json()["id"])
        server = await connection(author, "orders")
        await connection(caller, "orders", "own-key")
        body = {**DEFINITION, "mcps": [{"id": server["id"]}]}
        agent = (await author.post("/api/agents", json=body)).json()["id"]
        await publish_trial(author, service, owner, agent)
        grant, _ = await authorize_mcp(caller, agent)
        path = f"/api/agents/{agent}/mcp-access"
        params = {"grant_id": grant, "emergency": True}
        chat = {"agent_id": agent}
        cid = (await caller.post("/api/conversations", json=chat)).json()["id"]
        other = (await author.post("/api/conversations", json=chat)).json()["id"]
        await start(service, await service.admit(uid, cid, "Order", "order"))
        await start(service, await service.admit(owner, other, "Order", "other"))
        assert (await author.delete(path, params=params)).status_code == 409
        # Failing to enqueue cleanup must roll back the grant change and fencing.
        client, service.client = service.client, None
        assert (await caller.delete(path, params=params)).status_code == 503
        assert (await caller.get(path)).json()["grant_id"] == grant
        assert await state(caller, cid) == "running"
        service.client = client
        response = await caller.delete(path, params=params)
        assert response.raise_for_status().json()["stopping"] == 1
        assert await state(caller, cid) == "cancelling"
        assert await state(author, other) == "running"
        assert (await caller.delete(path, params=params)).status_code == 409
        assert not (await caller.get(path)).json()["granted"]


async def test_skill_emergency_stops_recipients_of_a_completed_agent_report(app):
    from scenarios import complete
    from test_model_settings import admin
    from test_skill_installations import public_skill
    from test_task_coordination import series

    from orchmesh.platform.coordination import delegate, reuse, task_result

    author, uid = await admin(app)
    async with (
        aclosing(author),
        aclosing(await authenticated(app, "two@example.com")) as user,
    ):
        service, root, peer = await series(app, user, count=1)
        skill = await public_skill(author)
        binding = {"id": skill["id"], "revision": skill["revision"]}
        agent = (
            (
                await author.post(
                    "/api/agents",
                    json={
                        **DEFINITION,
                        "skills": [binding],
                        "shareable": True,
                    },
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        await publish_trial(author, service, uid, agent)
        tid = (
            await delegate(
                service,
                root,
                "source",
                agent,
                "Quote",
                delivery="report",
                share_as="库存",
            )
        )["task_id"]
        await reuse(service, peer, "reuse", tid)
        await complete(service, tid, summary="inventory")
        assert (await task_result(service, peer, tid))["result"] == "inventory"
        path = f"/api/skills/{skill['id']}/state?emergency=true"
        body = {"enabled": False, "revision": skill["revision"]}
        assert (await user.put(path, json=body)).status_code == 403
        assert (
            await author.put(path, json={**body, "revision": "stale"})
        ).status_code == 409
        assert (
            await author.put(path, json={**body, "enabled": True})
        ).status_code == 422
        result = (await author.put(path, json=body)).raise_for_status().json()
        assert result["stopping"] == 1
        tasks = (
            await user.get(f"/api/conversations/{root.conversation_id}/tasks")
        ).json()
        assert {t["id"]: t["status"] for t in tasks} == {
            root.task_id: "cancelling",
            peer.task_id: "cancelling",
            tid: "succeeded",
        }


async def test_connection_emergency_only_stops_chats_bound_to_that_connection(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        uid = uuid.UUID((await client.get("/api/me")).json()["id"])
        other = (await client.post("/api/conversations")).json()["id"]
        await service.admit(uid, other, "before binding", "other")
        server = await connection(client, "orders")
        path = f"/api/mcp/{server['id']}"
        (
            await client.put(
                path + "/state", json={"id": server["id"], "enabled": True}
            )
        ).raise_for_status()
        cid = (await client.post("/api/conversations")).json()["id"]
        await service.admit(uid, cid, "bound", "bound")
        result = (
            (await client.delete(path, params={"emergency": True}))
            .raise_for_status()
            .json()
        )
        assert result["stopping"] == 1
        assert await state(client, cid) == "cancelling"
        assert await state(client, other) == "accepted"
