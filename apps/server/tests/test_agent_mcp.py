"""Agent-bound MCP connections are shared through the frozen author grant."""

import json
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from test_platform import DEFINITION
from test_session_lifecycle import configure

from orchmesh.storage import Task


async def connection(client, name, token="author-secret"):
    response = await client.post(
        "/api/mcp",
        json={"name": name, "url": "https://private.example/mcp", "token": token},
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_mcp_disabled_for_orchmesh_remains_available_to_bound_agents(
    app, monkeypatch
):
    from orchmesh.platform.mcp import agent_task_mcps

    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        mcp = await connection(client, "child-only")
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": False}
        )
        response = await client.post(
            "/api/agents", json={**DEFINITION, "mcps": [{"id": mcp["id"]}]}
        )
        assert response.status_code == 201, response.text
        agent = response.json()["id"]
        choices = (await client.get(f"/api/agents/{agent}/mcp")).json()
        assert choices[0]["orchmesh_enabled"] is False
        root_id = (await client.post("/api/conversations")).json()["id"]
        root_task = await manager.admit(owner, root_id, "Main assistant", "main-only")
        child_id = (
            await client.post("/api/conversations", json={"agent_id": "draft:" + agent})
        ).json()["id"]
        child_task = await manager.admit(
            owner, child_id, "Child assistant", "child-only"
        )
        async with manager.db.sessions() as session:
            assert (
                await agent_task_mcps(
                    session, manager.settings, await session.get(Task, root_task)
                )
                == []
            )
            configs = await agent_task_mcps(
                session, manager.settings, await session.get(Task, child_task)
            )
            assert [c["serverName"] for c in configs] == ["child-only"]
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": True}
        )
        async with manager.db.sessions() as session:
            assert (
                len(
                    await agent_task_mcps(
                        session, manager.settings, await session.get(Task, root_task)
                    )
                )
                == 1
            )
            assert (
                len(
                    await agent_task_mcps(
                        session, manager.settings, await session.get(Task, child_task)
                    )
                )
                == 1
            )


async def publish_trial(client, manager, owner, agent):
    cid = (
        await client.post("/api/conversations", json={"agent_id": "draft:" + agent})
    ).json()["id"]
    tid = await manager.admit(owner, cid, "Labeled MCP trial", str(uuid.uuid4()))
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, tid)
        task.status = "completed"
    response = await client.post(f"/api/agents/{agent}/publish", json={"confirm": True})
    assert response.status_code == 200, response.text
    return response.json()


async def test_agent_mcp_configuration_is_owned_and_public_metadata_has_no_credentials(
    app,
):
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(author), aclosing(caller):
        owned = await connection(author, "research")
        foreign = await connection(caller, "private-caller", "caller-secret")
        body = {**DEFINITION, "mcps": [{"id": owned["id"]}]}
        response = await author.post("/api/agents", json=body)
        assert response.status_code == 201, response.text
        agent = response.json()
        assert agent["draft"]["mcps"] == body["mcps"]
        choices = await author.get(f"/api/agents/{agent['id']}/mcp")
        assert choices.status_code == 200
        assert choices.json()[0]["id"] == owned["id"]
        assert (
            "author-secret" not in choices.text
            and "private.example" not in choices.text
        )
        assert (await caller.get(f"/api/agents/{agent['id']}/mcp")).status_code == 404
        assert (
            await author.put(
                f"/api/agents/{agent['id']}",
                json={**body, "mcps": [{"id": foreign["id"]}]},
            )
        ).status_code == 422
        assert (
            await author.put(
                f"/api/agents/{agent['id']}", json={**body, "mcps": body["mcps"] * 2}
            )
        ).status_code == 422
        await author.put(
            f"/api/mcp/{owned['id']}/state", json={"id": owned["id"], "enabled": False}
        )
        assert (
            await author.put(f"/api/agents/{agent['id']}", json=body)
        ).status_code == 200
        detail = (await author.get(f"/api/agents/{agent['id']}")).json()
        assert detail["draft_error"] is None


async def test_published_agent_shares_author_connection_and_pins_binding_across_edits(
    app, monkeypatch
):
    from orchmesh.platform.mcp import agent_task_mcps

    manager = configure(app, monkeypatch)
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(author), aclosing(caller):
        author_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        owned = await connection(author, "research")
        replacement = await connection(author, "other-author")
        await connection(caller, "research", "caller-secret")
        body = {**DEFINITION, "mcps": [{"id": owned["id"]}]}
        agent = (await author.post("/api/agents", json=body)).json()["id"]
        published = await publish_trial(author, manager, author_id, agent)
        visible = (await caller.get("/api/agents")).json()[0]
        assert visible["draft"]["mcps"] == [{"id": owned["id"], "name": "research"}]
        assert "author-secret" not in json.dumps(visible)
        assert "private.example" not in json.dumps(visible)
        cid = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        tid = await manager.admit(caller_id, cid, "Use the shared MCP", "shared-mcp")
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            assert task.version_id == published["published_version"]
            assert "secret" not in json.dumps(task.definition)
            configs = await agent_task_mcps(session, manager.settings, task)
            assert len(configs) == 1
            assert configs[0]["headers"]["Authorization"] == "Bearer author-secret"
            original = task.definition
            task.definition = {
                **original,
                "mcps": [{"id": replacement["id"], "name": "other-author"}],
            }
            with pytest.raises(HTTPException, match="版本不一致"):
                await agent_task_mcps(session, manager.settings, task)
            task.definition = original
        await author.put(
            f"/api/agents/{agent}", json={**body, "mcps": [{"id": replacement["id"]}]}
        )
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            configs = await agent_task_mcps(session, manager.settings, task)
            assert configs[0]["serverName"] == "research"
        await author.put(
            f"/api/mcp/{owned['id']}",
            json={
                "url": "https://changed.example/mcp",
                "token": "rotated-secret",
                "name": "renamed",
            },
        )
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            configs = await agent_task_mcps(session, manager.settings, task)
            assert configs[0]["url"] == "https://changed.example/mcp"
            assert configs[0]["serverName"] == "research"
            assert configs[0]["headers"]["Authorization"] == "Bearer rotated-secret"
        await author.put(
            f"/api/mcp/{owned['id']}/state", json={"id": owned["id"], "enabled": False}
        )
        async with manager.db.sessions() as session:
            assert (
                len(
                    await agent_task_mcps(
                        session, manager.settings, await session.get(Task, tid)
                    )
                )
                == 1
            )
        await author.delete(f"/api/mcp/{owned['id']}")
        async with manager.db.sessions() as session:
            with pytest.raises(HTTPException, match="MCP"):
                await agent_task_mcps(
                    session, manager.settings, await session.get(Task, tid)
                )
        another = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        with pytest.raises(HTTPException, match="MCP"):
            await manager.admit(
                caller_id, another, "Unavailable shared MCP", "revoked-mcp"
            )


async def test_agent_mcp_selection_does_not_change_default_assistant_autoload(
    app, monkeypatch
):
    from orchmesh.platform.mcp import agent_task_mcps

    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        mcp = await connection(client, "personal")
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": True}
        )
        plain = (await client.post("/api/conversations")).json()["id"]
        plain_task = await manager.admit(
            owner, plain, "Default assistant", "default-mcp"
        )
        agent = (await client.post("/api/agents", json=DEFINITION)).json()["id"]
        cid = (
            await client.post("/api/conversations", json={"agent_id": "draft:" + agent})
        ).json()["id"]
        trial = await manager.admit(owner, cid, "No bound MCP", "empty-mcp")
        async with manager.db.sessions() as session:
            assert (
                len(
                    await agent_task_mcps(
                        session, manager.settings, await session.get(Task, plain_task)
                    )
                )
                == 1
            )
            assert (
                await agent_task_mcps(
                    session, manager.settings, await session.get(Task, trial)
                )
                == []
            )
