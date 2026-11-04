import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from sqlalchemy import select

from orchmesh.platform.catalog import freeze_definition
from orchmesh.storage import AgentDefinition, AgentVersion, Skill, SkillRevision, Task

DEFINITION = {
    "name": "Translator",
    "description": "Short translations",
    "instructions": "Translate faithfully.",
    "tools": [],
    "knowledge_ids": [],
}


@pytest.mark.parametrize(
    ("tools", "expected"),
    [(None, ["execution", "web"]), ([], []), (["collaboration"], ["collaboration"])],
)
async def test_new_agents_default_to_code_and_web_and_keep_explicit_choices(
    app, tools, expected
):
    client = await authenticated(app)
    async with aclosing(client):
        definition = {key: value for key, value in DEFINITION.items() if key != "tools"}
        if tools is not None:
            definition["tools"] = tools
        response = await client.post("/api/agents", json=definition)
        assert response.status_code == 201
        agent = response.json()
        assert agent["draft"]["tools"] == expected
        saved = (await client.get(f"/api/agents/{agent['id']}")).json()
        assert saved["draft"]["tools"] == expected


async def test_drafts_private_publish_requires_confirmation_and_matching_trial(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        agent = (await one.post("/api/agents", json=DEFINITION)).json()
        identifier = agent["id"]
        assert agent["has_unpublished_changes"] is True
        assert agent["draft_error"] is None
        assert (await two.get("/api/agents")).json() == []
        assert (
            await two.put(f"/api/agents/{identifier}", json=DEFINITION)
        ).status_code == 404
        assert (
            await one.post(f"/api/agents/{identifier}/publish", json={"confirm": False})
        ).status_code == 422
        assert (
            await one.post(f"/api/agents/{identifier}/publish", json={"confirm": True})
        ).status_code == 409
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            session.add(
                Task(
                    id=str(uuid.uuid4()),
                    owner_id=owner,
                    request_id="trial",
                    conversation_id=cid,
                    root_id="trial",
                    agent_id="draft:" + identifier,
                    definition={**DEFINITION, "knowledge": []},
                    prompt="test",
                    status="completed",
                )
            )
        published = await one.post(
            f"/api/agents/{identifier}/publish", json={"confirm": True}
        )
        assert published.status_code == 200
        version = published.json()["published_version"]
        assert published.json()["has_unpublished_changes"] is False
        assert published.json()["draft_error"] is None
        changed = {**DEFINITION, "instructions": "A new unpublished instruction"}
        edited = await one.put(f"/api/agents/{identifier}", json=changed)
        assert edited.status_code == 200
        assert edited.json()["has_unpublished_changes"] is True
        assert (await one.get("/api/agents?mine=true")).json()[0][
            "has_unpublished_changes"
        ] is True
        public = (await two.get("/api/agents")).json()[0]
        assert public["draft"]["instructions"] == DEFINITION["instructions"]
        assert public["has_unpublished_changes"] is False
        assert public["draft_error"] is None
        async with app.state.db.sessions() as session:
            assert (await session.get(AgentVersion, version)).definition[
                "instructions"
            ] == DEFINITION["instructions"]
        assert (
            await one.post(f"/api/agents/{identifier}/publish", json={"confirm": True})
        ).status_code == 409
        restored = await one.put(f"/api/agents/{identifier}", json=DEFINITION)
        assert restored.json()["has_unpublished_changes"] is False
        assert (await one.get(f"/api/agents/{identifier}")).json()[
            "has_unpublished_changes"
        ] is False


async def test_publication_state_compares_effective_resources_and_contains_bad_drafts(
    app,
):
    client = await authenticated(app)
    async with aclosing(client):
        resource = {"title": "产品说明", "content": "第一版"}
        knowledge = (await client.post("/api/context/knowledge", json=resource)).json()[
            "id"
        ]
        async with app.state.db.sessions.begin() as session:
            session.add(
                Skill(
                    id="proof-skill",
                    name="proof",
                    description="说明",
                    source="upload",
                    revision="proof-v1",
                )
            )
            for revision in ("proof-v1", "proof-v2"):
                session.add(
                    SkillRevision(
                        id=revision,
                        definition={"name": "proof", "description": "说明"},
                        files={},
                    )
                )
        definition = {
            **DEFINITION,
            "knowledge_ids": [knowledge],
            "skills": [{"id": "proof-skill", "revision": "proof-v1"}],
        }
        agent = (await client.post("/api/agents", json=definition)).json()
        healthy = (await client.post("/api/agents", json=DEFINITION)).json()
        identifier = agent["id"]
        async with app.state.db.sessions.begin() as session:
            record = await session.get(AgentDefinition, identifier)
            frozen = await freeze_definition(session, record)
            session.add(
                AgentVersion(
                    id="resource-published", agent_id=identifier, definition=frozen
                )
            )
            record.published_version = "resource-published"

        async def state():
            response = await client.get(f"/api/agents/{identifier}")
            assert response.status_code == 200
            return response.json()

        assert (await state())["has_unpublished_changes"] is False
        await client.put(
            f"/api/context/knowledge/{knowledge}",
            json={**resource, "content": "第二版"},
        )
        assert (await state())["has_unpublished_changes"] is True
        await client.put(f"/api/context/knowledge/{knowledge}", json=resource)
        assert (await state())["has_unpublished_changes"] is False

        from orchmesh.storage import SkillPublication

        async with app.state.db.sessions.begin() as session:
            for revision in ("proof-v1", "proof-v2"):
                session.add(SkillPublication(skill_id="proof-skill", revision=revision))
        # Library updates do not change the pinned binding used by this draft.
        async with app.state.db.sessions.begin() as session:
            skill = await session.get(Skill, "proof-skill")
            skill.revision = "proof-v2"
        assert (await state())["has_unpublished_changes"] is False
        changed = {
            **definition,
            "skills": [{"id": "proof-skill", "revision": "proof-v2"}],
        }
        edited = await client.put(f"/api/agents/{identifier}", json=changed)
        assert edited.json()["has_unpublished_changes"] is True
        await client.put(f"/api/agents/{identifier}", json=definition)
        assert (await state())["has_unpublished_changes"] is False

        async with app.state.db.sessions.begin() as session:
            skill = await session.get(Skill, "proof-skill")
            skill.enabled = False
        listing = await client.get("/api/agents?mine=true")
        assert listing.status_code == 200
        rows = {item["id"]: item for item in listing.json()}
        assert rows[identifier]["has_unpublished_changes"] is True
        assert "编辑页" in rows[identifier]["draft_error"]
        assert rows[healthy["id"]]["draft_error"] is None
        assert (await state())["draft_error"] == rows[identifier]["draft_error"]
        public = (await client.get("/api/agents")).json()[0]
        assert public["has_unpublished_changes"] is False
        assert public["draft_error"] is None
        assert public["draft"] == frozen


@pytest.mark.parametrize(
    "missing_fields",
    [
        ("skills",),
        ("knowledge_ids",),
        ("knowledge",),
        ("skills", "knowledge_ids", "knowledge"),
    ],
)
async def test_optional_empty_resources_are_not_unpublished_changes(
    app, missing_fields
):
    client = await authenticated(app)
    async with aclosing(client):
        agent = (await client.post("/api/agents", json=DEFINITION)).json()
        identifier = agent["id"]
        async with app.state.db.sessions.begin() as session:
            record = await session.get(AgentDefinition, identifier)
            frozen = await freeze_definition(session, record)
            for field in missing_fields:
                frozen.pop(field)
            session.add(
                AgentVersion(
                    id="optional-resources", agent_id=identifier, definition=frozen
                )
            )
            record.published_version = "optional-resources"
            session.add(
                Skill(
                    id="new-skill",
                    name="new-skill",
                    description="说明",
                    source="upload",
                    revision="new-skill-v1",
                )
            )
            session.add(
                SkillRevision(
                    id="new-skill-v1",
                    definition={"name": "new-skill", "description": "说明"},
                    files={},
                )
            )
        detail = (await client.get(f"/api/agents/{identifier}")).json()
        assert detail["has_unpublished_changes"] is False
        assert detail["draft_error"] is None
        assert (await client.get("/api/agents?mine=true")).json()[0][
            "has_unpublished_changes"
        ] is False
        changed = {
            **DEFINITION,
            "skills": [{"id": "new-skill", "revision": "new-skill-v1"}],
        }
        updated = await client.put(f"/api/agents/{identifier}", json=changed)
        assert updated.status_code == 200
        assert updated.json()["has_unpublished_changes"] is True
        restored = await client.put(f"/api/agents/{identifier}", json=DEFINITION)
        assert restored.json()["has_unpublished_changes"] is False
        async with app.state.db.sessions() as session:
            version = await session.get(AgentVersion, "optional-resources")
            assert version.definition == frozen


async def test_missing_published_version_keeps_valid_draft_available(app):
    client = await authenticated(app)
    async with aclosing(client):
        agent = (await client.post("/api/agents", json=DEFINITION)).json()
        identifier = agent["id"]
        async with app.state.db.sessions.begin() as session:
            record = await session.get(AgentDefinition, identifier)
            record.published_version = "missing-version"
        response = await client.get(f"/api/agents/{identifier}")
        assert response.status_code == 200
        assert response.json()["has_unpublished_changes"] is True
        assert response.json()["draft_error"] is None
        listing = await client.get("/api/agents?mine=true")
        assert listing.status_code == 200
        assert listing.json()[0]["draft_error"] is None
        assert (await client.get("/api/agents")).json() == []


async def test_memory_ownership_disable_and_delete(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        item = (
            await one.post("/api/context/memory", json={"content": "Prefer Chinese"})
        ).json()["id"]
        assert (await two.get("/api/context/memory")).json() == []
        assert (await two.delete("/api/context/memory/" + item)).status_code == 404
        assert (
            await one.put(
                "/api/context/memory/" + item,
                json={"content": "Prefer Chinese", "enabled": False},
            )
        ).status_code == 200
        assert (await one.get("/api/context/memory")).json()[0]["enabled"] is False
        assert (await one.delete("/api/context/memory/" + item)).status_code == 200


async def test_knowledge_delete_requires_removing_draft_bindings(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        content = {"title": "业务规则", "content": "仅按已确认的规则回答。"}
        item = (await one.post("/api/context/knowledge", json=content)).json()["id"]
        definition = {**DEFINITION, "knowledge_ids": [item]}
        agents = [
            (await one.post("/api/agents", json={**definition, "name": name})).json()
            for name in ("销售助手", "支持助手")
        ]
        frozen = {**agents[0]["draft"], "knowledge": [content]}
        version_id = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(
                AgentVersion(id=version_id, agent_id=agents[0]["id"], definition=frozen)
            )
            agent = await session.get(AgentDefinition, agents[0]["id"])
            agent.published_version = version_id

        url = f"/api/context/knowledge/{item}"
        assert (await two.delete(url)).status_code == 404
        blocked = await one.delete(url)
        assert blocked.status_code == 409
        detail = blocked.json()["detail"]
        assert "请先到对应智能体中移除此资料，再删除。" in detail
        for agent in agents:
            assert agent["name"] in detail
            assert agent["id"][:8] in detail
            saved = (await one.get(f"/api/agents/{agent['id']}")).json()
            assert saved["draft"]["knowledge_ids"] == [item]
        assert (await one.get("/api/context/knowledge")).json()[0]["id"] == item

        archived, active = agents
        assert (await one.delete(f"/api/agents/{archived['id']}")).status_code == 200
        still_blocked = await one.delete(url)
        assert still_blocked.status_code == 409
        assert active["name"] in still_blocked.json()["detail"]
        assert archived["name"] not in still_blocked.json()["detail"]
        assert (
            await one.put(
                f"/api/agents/{active['id']}",
                json={**active["draft"], "knowledge_ids": []},
            )
        ).status_code == 200
        assert (await one.delete(url)).status_code == 200
        assert (await one.get("/api/context/knowledge")).json() == []
        async with app.state.db.sessions() as session:
            archived_agent = await session.get(AgentDefinition, archived["id"])
            assert archived_agent.archived is True
            assert archived_agent.draft["knowledge_ids"] == [item]
            version = await session.get(AgentVersion, version_id)
            assert version.definition == frozen


async def test_legacy_readonly_and_fork_preserve_file_binding(app):
    from orchmesh.storage import Conversation

    one = await authenticated(app)
    async with aclosing(one):
        cid = (await one.post("/api/conversations")).json()["id"]
        directory = uuid.uuid4()
        async with app.state.db.sessions.begin() as session:
            row = await session.get(Conversation, cid)
            row.legacy, row.directory_id = True, directory
            row.legacy_messages = [
                {"role": "user", "content": [{"type": "text", "text": "history"}]}
            ]
        assert (
            await one.post(
                f"/api/conversations/{cid}/runs", json={"text": "do not replay"}
            )
        ).status_code == 409
        child = (await one.post(f"/api/conversations/{cid}/fork")).json()
        assert child["directory_id"] == str(directory)
        state = (await one.get("/api/conversations/" + child["id"])).json()
        assert (
            state["read_only"] is False
            and state["messages"][0]["content"][0]["text"] == "history"
        )


async def test_collaboration_wait_cycles_are_rejected_without_depth_limits(app):
    import pytest

    from orchmesh.storage import TaskWait

    owner = uuid.uuid4()
    async with app.state.db.sessions.begin() as session:
        for identifier in ("root", "a", "b"):
            session.add(
                Task(
                    id=identifier,
                    owner_id=owner,
                    request_id=identifier,
                    conversation_id="c",
                    root_id="root",
                    prompt=identifier,
                    definition={},
                    status="running",
                )
            )
    async with app.state.db.sessions() as session:
        first, second = await session.get(Task, "a"), await session.get(Task, "b")
    await app.state.manager.protocol.attach_wait(first, "b")
    with pytest.raises(ValueError, match="cycle"):
        await app.state.manager.protocol.attach_wait(second, "a")
    async with app.state.db.sessions() as session:
        edges = (await session.scalars(select(TaskWait))).all()
        assert len(edges) == 1


async def test_artifact_download_checks_owner_and_preserves_ranges(app, tmp_path):
    from orchmesh.storage import Artifact

    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        path = tmp_path / "artifact" / "report.txt"
        path.parent.mkdir()
        path.write_text("artifact-content")
        identifier = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(
                Artifact(
                    id=identifier,
                    owner_id=owner,
                    task_id="t",
                    conversation_id="c",
                    name=path.name,
                    path=str(path),
                    digest="unused",
                    size=path.stat().st_size,
                )
            )
        reference = f"@artifacts/{identifier}/report.txt"
        response = await one.get(
            "/api/workspace/file",
            params={"path": reference},
            headers={"Range": "bytes=0-7"},
        )
        assert response.status_code == 206 and response.content == b"artifact"
        assert (
            await two.get("/api/workspace/file", params={"path": reference})
        ).status_code == 404
        assert (
            await one.get(
                "/api/workspace/file",
                params={"path": reference.replace("report.txt", "other.txt")},
            )
        ).status_code == 404


async def test_inputs_preserve_owner_and_readonly_boundary(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        response = await one.post(
            f"/api/conversations/{cid}/inputs",
            files={"file": ("notes.md", b"PRIVATE_INPUT")},
        )
        assert response.status_code == 201
        files = (await one.get(f"/api/conversations/{cid}/inputs")).json()
        assert len(files) == 1 and files[0]["name"] == "notes.md"
        assert (await two.get(f"/api/conversations/{cid}/inputs")).status_code == 404
        assert (
            await two.post(
                f"/api/conversations/{cid}/inputs",
                files={"file": ("other.md", b"OTHER")},
            )
        ).status_code == 404
        assert (
            await two.get("/api/workspace/file", params={"path": files[0]["path"]})
        ).status_code == 404
        assert (
            await one.get("/api/workspace/file", params={"path": files[0]["path"]})
        ).content == b"PRIVATE_INPUT"
        await one.patch(f"/api/conversations/{cid}", json={"archived": True})
        assert (
            await one.post(
                f"/api/conversations/{cid}/inputs", files={"file": ("late.md", b"LATE")}
            )
        ).status_code == 409


async def test_invalid_question_answer_does_not_persist(app):
    from orchmesh.storage import Answer

    one = await authenticated(app)
    async with aclosing(one):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            session.add(
                Task(
                    id="question-test",
                    owner_id=owner,
                    request_id="question",
                    conversation_id=cid,
                    root_id="question-test",
                    prompt="p",
                    definition={},
                    status="waiting",
                    questions=[
                        {
                            "callId": "call",
                            "questions": [{"id": "language", "question": "Language?"}],
                        }
                    ],
                )
            )
        response = await one.post(
            "/api/tasks/question-test/answers",
            json={"call_id": "call", "answer": {"answers": []}},
        )
        assert response.status_code == 422
        async with app.state.db.sessions() as session:
            assert await session.get(Answer, "question-test:call") is None


async def test_recovery_waits_for_admitted_children_even_before_wait_edge(
    app, monkeypatch
):
    from orchmesh.storage import TaskWait

    owner = uuid.uuid4()
    async with app.state.db.sessions.begin() as session:
        for identifier, parent in (
            ("root-recovery", None),
            ("admitted", "root-recovery"),
            ("shared", None),
        ):
            session.add(
                Task(
                    id=identifier,
                    parent_id=parent,
                    root_id="root-recovery",
                    owner_id=owner,
                    request_id=identifier,
                    conversation_id="c",
                    definition={},
                    prompt="p",
                    status="running",
                )
            )
        session.add(
            TaskWait(
                waiter_id="root-recovery",
                dependency_id="shared",
                root_id="root-recovery",
            )
        )
    seen = []

    async def official_wait(identifier, user):
        assert user == owner
        seen.append(identifier)
        return {"task_id": identifier, "status": "completed", "result": []}

    monkeypatch.setattr(app.state.manager.protocol, "wait_status", official_wait)
    async with app.state.db.sessions() as session:
        root = await session.get(Task, "root-recovery")
    restored = await app.state.manager.protocol.recover_dependencies(root)
    assert seen == ["admitted", "shared"]
    assert len(restored) == 2


async def test_delegation_exposes_only_separate_start_wait_and_result():
    from unittest.mock import Mock

    import pytest

    from orchmesh.platform.tools import definitions, invoke

    names = {tool["name"] for tool in definitions(True, True)}
    assert "delegate_task" not in names
    assert {"start_agent_task", "wait_for_tasks", "get_task_result"} <= names
    # Reject removed names before consulting receipts or opening a workflow.
    engine = Mock()
    with pytest.raises(ValueError, match="Unknown platform tool"):
        await invoke(engine, Mock(), "delegate_task", {}, "old-call")
    engine.db.sessions.assert_not_called()
