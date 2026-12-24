import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import complete, configure

from orchmesh.platform.publication import freeze_definition
from orchmesh.storage import AgentDefinition, AgentVersion, Skill, SkillRevision

DEFINITION = {
    "name": "Translator",
    "description": "Short translations",
    "instructions": "Translate faithfully.",
    "tools": [],
    "knowledge_ids": [],
}


@pytest.mark.parametrize(
    ("tools", "expected"),
    [(None, []), ([], []), (["collaboration"], ["collaboration"])],
)
async def test_new_agents_default_to_no_tools_and_keep_explicit_choices(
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
        assert agent["draft"]["shareable"] is False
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
        url = f"/api/agents/{identifier}"
        edit = {**DEFINITION, "expected_revision": agent["revision"]}
        assert (await two.put(url, json=edit)).status_code == 404
        assert (
            await one.post(url + "/publish", json={"confirm": True})
        ).status_code == 422
        assert (
            await one.post(
                url + "/publish",
                json={
                    "trial_task_id": "missing",
                    "expected_revision": agent["revision"],
                },
            )
        ).status_code == 409
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        manager = configure(app)
        cid = (
            await one.post(
                "/api/conversations",
                json={"agent_id": identifier, "trial_revision": agent["revision"]},
            )
        ).json()["id"]
        first = await manager.admit(owner, cid, "test", "trial")
        current = (await one.get(url)).json()
        proof = {"trial_task_id": first, "expected_revision": current["revision"]}
        assert (await one.post(url + "/publish", json=proof)).status_code == 409
        await complete(manager, first)
        second = await manager.admit(owner, cid, "again", "repeat")
        await complete(manager, second)
        preview = (await one.get(url)).json()
        assert [trial["id"] for trial in preview["successful_trials"]] == [
            second,
            first,
        ]
        assert (await one.put(url, json=edit)).status_code == 409
        published = await one.post(url + "/publish", json=proof)
        assert published.status_code == 200, published.text
        version = published.json()["published_version"]
        assert version == current["candidate_version"] == preview["candidate_version"]
        assert published.json()["has_unpublished_changes"] is False
        assert published.json()["draft_error"] is None
        assert (await one.post(url + "/publish", json=proof)).json() == published.json()
        changed = {
            **DEFINITION,
            "instructions": "A new unpublished instruction",
            "expected_revision": published.json()["revision"],
        }
        edited = await one.put(url, json=changed)
        assert edited.status_code == 200
        assert edited.json()["has_unpublished_changes"] is True
        assert (await one.get("/api/agents?mine=true")).json()[0][
            "has_unpublished_changes"
        ] is True
        public = (await two.get("/api/agents")).json()[0]
        assert public == {
            "id": identifier,
            "name": DEFINITION["name"],
            "description": DEFINITION["description"],
            "tools": [],
            "shareable": False,
            "published_version": version,
        }
        async with app.state.db.sessions() as session:
            selected = await session.get(AgentVersion, version)
            assert selected.accepted_trial_task_id == first and selected.published_at
            assert selected.definition["instructions"] == DEFINITION["instructions"]
        assert (await one.post(url + "/publish", json=proof)).status_code == 409
        restored = await one.put(
            url, json={**DEFINITION, "expected_revision": edited.json()["revision"]}
        )
        assert restored.json()["has_unpublished_changes"] is False
        assert restored.json()["candidate_version"] is None
        proof["expected_revision"] = restored.json()["revision"]
        assert (await one.post(url + "/publish", json=proof)).status_code == 409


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
        edited = await client.put(
            f"/api/agents/{identifier}",
            json={**changed, "expected_revision": agent["revision"]},
        )
        assert edited.json()["has_unpublished_changes"] is True
        await client.put(
            f"/api/agents/{identifier}",
            json={**definition, "expected_revision": edited.json()["revision"]},
        )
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
        assert "draft" not in public
        assert "knowledge" not in public and "draft_error" not in public


@pytest.mark.parametrize(
    "field", ["capabilities", "model", "deps_schema", "knowledge", "published_version"]
)
async def test_drafts_reject_untrusted_spec_and_platform_fields(app, field):
    async with aclosing(await authenticated(app)) as client:
        response = await client.post("/api/agents", json={**DEFINITION, field: []})
        assert response.status_code == 422
        assert (await client.get("/api/agents?mine=true")).json() == []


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
        assert (
            await one.delete(
                f"/api/agents/{archived['id']}",
                params={"expected_revision": archived["revision"]},
            )
        ).status_code == 200
        still_blocked = await one.delete(url)
        assert still_blocked.status_code == 409
        assert active["name"] in still_blocked.json()["detail"]
        assert archived["name"] not in still_blocked.json()["detail"]
        assert (
            await one.put(
                f"/api/agents/{active['id']}",
                json={
                    **active["draft"],
                    "knowledge_ids": [],
                    "expected_revision": active["revision"],
                },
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
            state["read_only"] is False and state["messages"][0]["content"] == "history"
        )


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


async def test_unusable_input_names_cannot_poison_the_next_sandbox(app):
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/inputs"
        for name in ("超" * 90 + ".txt", ".."):
            response = await client.post(url, files={"file": (name, b"not-staged")})
            assert response.status_code == 422, (name, response.json())
        assert (await client.get(url)).json() == []
        response = await client.post(
            url, files={"file": (r"C:\fakepath\报价 单.md", b"ok")}
        )
        assert response.status_code == 201
        [saved] = (await client.get(url)).json()
        assert saved["name"] == "报价 单.md"
        assert (
            await client.get("/api/workspace/file", params={"path": saved["path"]})
        ).content == b"ok"


async def test_file_picker_distinguishes_same_name_deliveries_and_uploads(app):
    from scenarios import task_row

    from orchmesh.platform.artifacts import publish_item, store

    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/inputs"
        name = "采购.csv"
        await client.post(url, files={"file": (name, b"original")})
        directory = app.state.manager.settings.data_dir
        for content in (b"first", b"revision"):
            task = task_row(owner, cid)
            item = await store(directory, task.id, "result", 0, name, content)
            async with app.state.db.sessions.begin() as session:
                session.add(task)
                publish_item(session, directory, task, item)

        files = (await client.get(url + "?delegable=true")).json()
        assert [f["source"] for f in files] == ["delivery", "delivery", "upload"]
        assert files[0]["created_at"] > files[1]["created_at"] > files[2]["created_at"]
        for file, expected in zip(
            files, (b"revision", b"first", b"original"), strict=True
        ):
            assert file["name"] == name
            download = await client.get(
                "/api/workspace/file", params={"path": file["path"]}
            )
            assert download.content == expected
        assert (await client.get(url)).json() == files[2:]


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


async def test_collaboration_exposes_discovery_start_reuse_wait_and_collection():

    from toolkit import all_tools, toolset

    names = set(toolset(all_tools(None)).tools)
    assert {
        "discover_agents",
        "list_agent_tasks",
        "start_agent_task",
        "reuse_agent_task",
        "wait_for_tasks",
        "get_task_result",
    } <= names
    assert {"bash", "request_execution", "delegate_task"}.isdisjoint(names)


async def test_candidate_and_trial_window_commit_only_with_enqueue(app):
    from sqlalchemy import select

    from orchmesh.storage import Conversation, Task

    async with aclosing(await authenticated(app)) as client:
        manager = configure(app)
        draft = {**DEFINITION, "tools": ["web", "execution", "web"]}
        agent = (await client.post("/api/agents", json=draft)).json()
        assert agent["draft"]["tools"] == ["execution", "web"]
        binding = {"agent_id": agent["id"], "trial_revision": agent["revision"]}
        cid = (await client.post("/api/conversations", json=binding)).json()["id"]
        runs = f"/api/conversations/{cid}/runs"
        prompt = {"text": "try", "request_id": "candidate"}
        enqueue = manager.client.enqueue_in_transaction
        enqueue.side_effect = RuntimeError("injected failure")
        assert (await client.post(runs, json=prompt)).status_code == 500
        async with manager.db.sessions() as session:
            assert await session.scalar(select(AgentVersion.id)) is None
            assert await session.scalar(select(Task.id)) is None
            assert (await session.get(Conversation, cid)).agent_version is None
        path = f"/api/agents/{agent['id']}"
        current = (await client.get(path)).json()
        assert current["revision"] == agent["revision"]
        assert current["candidate_version"] is None
        enqueue.side_effect = None
        submitted = (
            (await client.post(runs, json=prompt)).raise_for_status().json()["id"]
        )
        await complete(manager, submitted)
        current = (await client.get(path)).json()
        assert current["successful_trials"][0]["id"] == submitted
        same = (
            await client.put(
                path,
                json={
                    **draft,
                    "tools": ["execution", "web"],
                    "expected_revision": current["revision"],
                },
            )
        ).json()
        assert same["revision"] == current["revision"]
        assert same["candidate_version"] == current["candidate_version"]
        # Draft edits cannot change an existing Task or re-certify it by undo.
        for change in [{**draft, "name": "Different"}, draft]:
            current = (
                await client.put(
                    path, json={**change, "expected_revision": current["revision"]}
                )
            ).json()
            assert current["candidate_version"] is None
        assert (
            await client.post(
                path + "/publish",
                json={
                    "expected_revision": current["revision"],
                    "trial_task_id": submitted,
                },
            )
        ).status_code == 409
        menu = await client.get("/api/capabilities", params={"conversation_id": cid})
        assert menu.raise_for_status().json() == {"skills": []}
        assert (await client.post(runs, json=prompt)).json()["id"] == submitted
        assert (await client.post(runs, json={"text": "again"})).status_code == 409
        async with manager.db.sessions() as session:
            task = await session.get(Task, submitted)
            task.inputs.execution_spec["definition"] = {
                "instructions": "arbitrary",
                "tools": ["collaboration"],
            }
            assert task.definition["instructions"] == DEFINITION["instructions"]
            assert task.definition["tools"] == ["execution", "web"]


async def test_chat_trial_is_one_transaction_and_request_identity_covers_the_card(app):
    from sqlalchemy import select

    from orchmesh.storage import Conversation, Task

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        agent = (await client.post("/api/agents", json=DEFINITION)).json()
        path = f"/api/agents/{agent['id']}/trials"
        body = {
            "expected_revision": agent["revision"],
            "prompt": "请确认发布",
            "card_id": str(uuid.uuid4()),
            "request_id": "same-example",
        }
        for invalid in (
            {"prompt": "  "},
            {"request_id": " "},
            {"card_id": "bad"},
            {"expected_revision": True},
            {"skills": []},
            {"memory_enabled": True},
            {"quote": "copied context"},
        ):
            response = await client.post(path, json={**body, **invalid})
            assert response.status_code == 422

        enqueue = manager.client.enqueue_in_transaction
        enqueue.side_effect = RuntimeError("enqueue failed")
        assert (await client.post(path, json=body)).status_code == 500
        async with manager.db.sessions() as session:
            assert await session.scalar(select(Conversation.id)) is None
            assert await session.scalar(select(AgentVersion.id)) is None
            assert await session.scalar(select(Task.id)) is None
            draft = await session.get(AgentDefinition, agent["id"])
            assert draft.revision == agent["revision"] and not draft.candidate_version

        enqueue.reset_mock(side_effect=True)
        started = (await client.post(path, json=body)).raise_for_status().json()
        assert (await client.post(path, json=body)).json() == started
        for conflict in (
            {"expected_revision": started["revision"]},
            {"card_id": str(uuid.uuid4())},
            {"prompt": "another"},
        ):
            response = await client.post(path, json={**body, **conflict})
            assert response.status_code == 409
        assert enqueue.call_count == 1
        async with manager.db.sessions() as session:
            trial = await session.get(Task, started["task_id"])
            chat = await session.get(Conversation, started["conversation_id"])
            assert trial.trial and trial.root_id == trial.id
            assert trial.version_id == chat.agent_version == started["version_id"]
            assert not chat.memory_enabled and not chat.session_fork
            assert not trial.inputs.execution_spec["grants"]
            assert not trial.definition.get("agent_authoring")


async def test_successful_trial_distinguishes_failed_tools_and_unconfirmed_writes(
    app, monkeypatch
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from pydantic_ai.messages import ModelRequest, ToolReturnPart
    from scenarios import start

    from orchmesh.platform import transcript
    from orchmesh.platform.lifecycle import finish
    from orchmesh.platform.operations import begin_effect, unknown_result
    from orchmesh.storage import Task

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        draft = (await client.post("/api/agents", json=DEFINITION)).json()
        path = "/api/agents/" + draft["id"]
        trial = (
            (
                await client.post(
                    path + "/trials",
                    json={
                        "expected_revision": draft["revision"],
                        "prompt": "try",
                        "request_id": "with-notices",
                        "card_id": str(uuid.uuid4()),
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        tid = trial["task_id"]
        token = await start(manager, tid)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            await begin_effect(session, task, "op", "mcp__test__send", {})
            await finish(session, manager, token, "succeeded", {"summary": "done"})
        (record,) = (
            await client.get(f"/api/conversations/{trial['conversation_id']}/tasks")
        ).json()
        assert record["notices"][0]["operation_id"] == "op"

        message = ModelRequest(
            parts=[
                ToolReturnPart("run_command", {"exit_code": 7}),
                ToolReturnPart("mcp__test__send", unknown_result()),
                ToolReturnPart("read", "ok"),
            ]
        )
        monkeypatch.setattr(
            transcript,
            "entries",
            AsyncMock(return_value=[SimpleNamespace(message=message)]),
        )
        (preview,) = (await client.get(path)).json()["successful_trials"]
        assert preview["tools"] == ["read"]
        assert preview["failed_tools"] == ["mcp__test__send", "run_command"]
