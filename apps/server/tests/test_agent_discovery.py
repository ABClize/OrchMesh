import uuid
from contextlib import aclosing

from conftest import authenticated
from test_runtime_policies import admitted, model_server, no_release
from test_session_lifecycle import configure

from orchmesh.platform.tools import invoke
from orchmesh.storage import AgentDefinition, AgentVersion, Task


async def test_discovery_returns_only_published_active_catalog_entries(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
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
        result = await invoke(manager, task, "discover_agents", {}, "discover")
        assert result["source"] == "published_agent_catalog"
        assert result["total"] == 1
        assert result["agents"] == [
            {"id": "published", "name": "published", "description": "Available helper"}
        ]
        assert "private-instructions" not in str(result)


async def test_orchmesh_prompt_contains_current_published_catalog_on_followups(
    app, monkeypatch
):
    async with model_server(None) as (url, requests):
        manager, first_id = await admitted(app, url)
        monkeypatch.setattr(manager.sandboxes, "release", no_release)
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, first_id)
            owner, conversation = task.owner_id, task.conversation_id
            session.add(
                AgentDefinition(
                    id="catalog-helper",
                    owner_id=owner,
                    name="UNPUBLISHED_DRAFT_NAME",
                    description="UNPUBLISHED_DRAFT_DESCRIPTION",
                    draft={"instructions": "PRIVATE_AGENT_INSTRUCTIONS"},
                    published_version="catalog-v1",
                )
            )
            session.add(
                AgentVersion(
                    id="catalog-v1",
                    agent_id="catalog-helper",
                    definition={
                        "name": "Published Helper First",
                        "description": "CATALOG_FIRST_CAPABILITY",
                        "instructions": "PRIVATE_AGENT_INSTRUCTIONS",
                    },
                )
            )
        first = await manager.run(first_id, False, None)
        assert first["phase"] == "completed"
        first_system = "\n".join(
            str(m["content"]) for m in requests[0]["messages"] if m["role"] == "system"
        )
        assert "Published Helper First" in first_system
        assert "CATALOG_FIRST_CAPABILITY" in first_system
        assert "catalog-helper" in first_system
        assert "PRIVATE_AGENT_INSTRUCTIONS" not in first_system
        assert "UNPUBLISHED_DRAFT" not in first_system
        async with app.state.db.sessions.begin() as session:
            (await session.get(Task, first_id)).status = "completed"
            agent = await session.get(AgentDefinition, "catalog-helper")
            agent.published_version = "catalog-v2"
            session.add(
                AgentVersion(
                    id="catalog-v2",
                    agent_id="catalog-helper",
                    definition={
                        "name": "Published Helper Second",
                        "description": "CATALOG_SECOND_CAPABILITY",
                        "instructions": "PRIVATE_AGENT_INSTRUCTIONS",
                    },
                )
            )
        second_id = await manager.admit(
            owner, conversation, "Follow up", "catalog-followup"
        )
        second = await manager.run(second_id, False, None)
        assert second["phase"] == "completed"
        assert len(requests) == 2
        second_system = "\n".join(
            str(m["content"]) for m in requests[1]["messages"] if m["role"] == "system"
        )
        assert "Published Helper Second" in second_system
        assert "CATALOG_SECOND_CAPABILITY" in second_system
        assert "CATALOG_FIRST_CAPABILITY" not in second_system
        assert "PRIVATE_AGENT_INSTRUCTIONS" not in second_system
        async with app.state.db.sessions.begin() as session:
            (await session.get(Task, second_id)).status = "completed"
            (await session.get(AgentDefinition, "catalog-helper")).archived = True
        third_id = await manager.admit(
            owner, conversation, "After removal", "catalog-removed"
        )
        third = await manager.run(third_id, False, None)
        assert third["phase"] == "completed"
        assert len(requests) == 3
        third_system = "\n".join(
            str(m["content"]) for m in requests[2]["messages"] if m["role"] == "system"
        )
        assert '"agents": []' in third_system
        assert "CATALOG_SECOND_CAPABILITY" not in third_system
