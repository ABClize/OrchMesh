import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from pydantic import ValidationError
from scenarios import configure, execute_tool, start
from toolkit import invoke

from orchmesh.storage import AgentDefinition, AgentVersion, Task


async def test_discovery_returns_only_published_active_catalog_entries(app):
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
                        draft={
                            "name": identifier,
                            "description": "Private preview",
                            "instructions": "private-instructions",
                        },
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
                        draft={"name": identifier},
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
                "deliveries": ["report"],
                "shareable": False,
                "version_id": "version:published",
                "name": "published",
                "description": "Available helper",
            }
        ]
        assert "private-instructions" not in str(result)
        async with manager.db.sessions.begin() as session:
            row = await session.get(Task, tid)
            row.inputs.execution_spec = {
                **row.inputs.execution_spec,
                "definition": {**row.definition, "tools": []},
            }
        with pytest.raises(HTTPException) as denied:
            await execute_tool(manager, task, "discover_agents", {}, "forged")
        assert denied.value.status_code == 403


async def test_discovery_pages_summaries_and_searches_only_published_fields(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with manager.db.sessions.begin() as session:
            for index in reversed(range(7)):
                identifier = f"agent-{index}"
                version = f"live-{index}"
                session.add(
                    AgentDefinition(
                        id=identifier,
                        owner_id=owner,
                        draft={
                            "name": "Private draft",
                            "description": "private preview",
                        },
                        published_version=version,
                    )
                )
                session.add(
                    AgentVersion(
                        id=version,
                        agent_id=identifier,
                        definition={
                            "name": "Helper",
                            "description": "x" * 1800
                            + (" 订单" if index == 5 else " agent-6"),
                            "instructions": "sensitive",
                        },
                    )
                )
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Search", "page")
        token = await start(manager, tid)

        async def search(**args):
            return await invoke(manager, token, "discover_agents", args)

        first = await search()
        assert first["total"] == 7 and first["has_more"]
        assert [a["id"] for a in first["agents"]] == [f"agent-{i}" for i in range(5)]
        assert all(len(a["description"]) <= 240 for a in first["agents"])
        assert "sensitive" not in str(first) and "Private" not in str(first)
        second = await search(offset=first["next_offset"])
        assert not second["has_more"]
        assert [a["id"] for a in second["agents"]] == ["agent-5", "agent-6"]
        assert (await search(query="agent-6", limit=1))["agents"][0]["id"] == "agent-6"
        found = await search(query="  HELPER 订单 ")
        assert found["total"] == 1 and found["agents"][0]["version_id"] == "live-5"
        for term in ("private", "sensitive", "%", "_"):
            assert (await search(query=term))["agents"] == []
        for args in (
            {"limit": 21},
            {"offset": -1},
            {"limit": True},
            {"query": "x" * 201},
        ):
            with pytest.raises(ValidationError):
                await search(**args)


async def test_published_catalog_is_fresh_on_demand_and_absent_from_followup_prompts(
    app,
):
    from test_task_coordination import published

    from orchmesh.platform.lifecycle import finish
    from orchmesh.platform.turn import prepare

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        aid = await published(manager, owner, name="Catalog Helper", shareable=True)

        async def request(label):
            tid = await manager.admit(owner, cid, label, label)
            token = await start(manager, tid)
            async with manager.db.sessions.begin() as session:
                turn = await prepare(session, await session.get(Task, tid), token)
            assert "Catalog Helper" not in turn.instructions
            assert "Next Helper" not in turn.instructions
            assert "Current capability" not in turn.instructions
            result = await invoke(manager, token, "discover_agents", {})
            async with manager.db.sessions.begin() as session:
                await finish(session, manager, token, "succeeded", {"summary": "done"})
            return result["agents"]

        first = await request("one")
        assert first[0]["name"] == "Catalog Helper" and "只提供报价" not in str(first)
        assert first[0]["shareable"] is True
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
        assert second == [
            {
                "id": aid,
                "version_id": "two",
                "deliveries": ["report"],
                "shareable": False,
                "name": "Next Helper",
                "description": "Current capability",
            }
        ]
        async with manager.db.sessions.begin() as session:
            (await session.get(AgentDefinition, aid)).archived = True
        assert await request("three") == []
