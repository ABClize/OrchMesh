import uuid
from contextlib import aclosing

from conftest import authenticated
from scenarios import configure, execute_tool, start

from orchmesh.storage import AgentDefinition, AgentVersion, Task


async def test_discovery_returns_only_published_active_catalog_entries(
    app, monkeypatch
):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with app.state.db.sessions.begin() as session:
            for identifier, published, archived in (
                ("published", True, False),
                ("private-draft", False, False),
                ("archived", True, True),
            ):
                session.add(
                    AgentDefinition(
                        id=identifier,
                        owner_id=owner,
                        name=identifier,
                        description="Available helper",
                        draft={"instructions": "private-instructions"},
                        published_version="version:" + identifier
                        if published
                        else None,
                        archived=archived,
                    )
                )
                if published:
                    session.add(
                        AgentVersion(
                            id="version:" + identifier,
                            agent_id=identifier,
                            definition={
                                "name": identifier,
                                "description": "Available helper",
                            },
                        )
                    )
            for identifier, version in (
                ("missing-version", "missing"),
                ("mismatched-version", "version:published"),
            ):
                session.add(
                    AgentDefinition(
                        id=identifier,
                        owner_id=owner,
                        name=identifier,
                        draft={},
                        published_version=version,
                    )
                )
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Which agents can you call?", "discovery")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        result = await execute_tool(manager, task, "discover_agents", {}, "discover")
        assert result["source"] == "published_agent_catalog"
        assert result["total"] == 1
        assert result["agents"] == [
            {
                "id": "published",
                "version_id": "version:published",
                "name": "published",
                "description": "Available helper",
            }
        ]
        assert "private-instructions" not in str(result)


async def test_orchmesh_prompt_contains_current_published_catalog_on_followups(
    app, monkeypatch
):
    from test_task_coordination import published

    from orchmesh.platform.agent import prepare
    from orchmesh.platform.lifecycle import finish

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        aid = await published(manager, owner, name="Catalog Helper")

        async def request(label):
            tid = await manager.admit(owner, cid, label, label)
            token = await start(manager, tid)
            async with manager.db.sessions.begin() as session:
                turn = await prepare(session, await session.get(Task, tid), token)
                await finish(session, manager, token, "succeeded", {"summary": "done"})
                return turn.instructions

        first = await request("one")
        assert "Catalog Helper" in first and "只提供报价" not in first
        async with manager.db.sessions.begin() as session:
            agent = await session.get(AgentDefinition, aid)
            updated = AgentVersion(
                id="two",
                agent_id=aid,
                definition={
                    "name": "Next Helper",
                    "description": "Current capability",
                    "instructions": "SECRET",
                },
            )
            session.add(updated)
            agent.published_version = updated.id
        second = await request("two")
        assert "Next Helper" in second and "Current capability" in second
        assert "Catalog Helper" not in second and "SECRET" not in second
        async with manager.db.sessions.begin() as session:
            (await session.get(AgentDefinition, aid)).archived = True
        assert "Next Helper" not in await request("three")
