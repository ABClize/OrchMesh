import json
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from sqlalchemy import select
from test_model_settings import admin
from test_session_lifecycle import configure
from test_skill_installations import public_skill

from orchmesh.platform.tools import definitions, invoke
from orchmesh.prompt_settings import DEFAULTS, read_prompts
from orchmesh.storage import AgentDefinition, Knowledge, Task


async def test_legacy_skill_queries_keep_their_original_scopes(app, monkeypatch):
    manager = configure(app, monkeypatch)
    client, owner = await admin(app)
    async with aclosing(client):
        installed = await public_skill(client, "my-installed")
        catalog_only = await public_skill(client, "catalog-only")
        await client.put(f"/api/skill-installations/{installed['id']}")
        draft_response = await client.post(
            "/api/skill-authoring/drafts",
            json={
                "content": (
                    "---\nname: my-private\ndescription: Private proof\n"
                    "---\nPrivate body."
                ),
                "request_id": "my-private",
            },
        )
        assert draft_response.status_code == 200, draft_response.text
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "What skills do you have?", "my-skills")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        result = await invoke(manager, task, "list_skills", {}, "my-list")
        assert {item["name"] for item in result["skills"]} == {
            "my-installed",
            "my-private",
        }
        assert result["scope"] == "mine" and result["current_task_skills"] == []
        assert not any(item["available_in_current_task"] for item in result["skills"])
        private = draft_response.json()
        preview = await invoke(
            manager, task, "inspect_skill", {"id": private["id"]}, "my-preview"
        )
        assert preview["kind"] == "draft" and preview["preview_only"]
        assert preview["definition"]["content"] == "Private body."
        with pytest.raises(ValueError, match="我的技能"):
            await invoke(
                manager, task, "inspect_skill", {"id": catalog_only["id"]}, "peek"
            )
        other = await authenticated(app, "two@example.com")
        async with aclosing(other):
            foreign = await other.post(
                "/api/skill-authoring/drafts",
                json={
                    "content": (
                        "---\nname: other-private\ndescription: Private\n"
                        "---\nOther body."
                    ),
                    "request_id": "other-private",
                },
            )
            assert foreign.status_code == 200, foreign.text
            for scope in ("mine", "catalog", "current"):
                with pytest.raises(ValueError, match="我的技能"):
                    await invoke(
                        manager,
                        task,
                        "inspect_skill",
                        {"id": foreign.json()["id"], "scope": scope},
                        "foreign:" + scope,
                    )
        catalog = await invoke(
            manager, task, "list_skills", {"scope": "catalog"}, "catalog"
        )
        assert {item["name"] for item in catalog["skills"]} == {
            "my-installed",
            "catalog-only",
        }
        catalog_preview = await invoke(
            manager,
            task,
            "inspect_skill",
            {"id": catalog_only["id"], "scope": "catalog"},
            "catalog-preview",
        )
        assert catalog_preview["preview_only"]
        assert not catalog_preview["available_in_current_task"]
        bound = await invoke(
            manager,
            task,
            "save_agent_draft",
            {
                "name": "Catalog skill helper",
                "description": "Uses a public catalog binding",
                "instructions": "Follow the bound skill",
                "skills": [
                    {"id": catalog_only["id"], "revision": catalog_only["revision"]}
                ],
            },
            "catalog-binding",
        )
        assert bound["definition"]["skills"][0]["id"] == catalog_only["id"]
        current = await invoke(
            manager, task, "list_skills", {"scope": "current"}, "current"
        )
        assert current["skills"] == []
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, tid)).definition["skills"] == []


async def test_current_skill_query_keeps_the_tasks_frozen_version(app, monkeypatch):
    manager = configure(app, monkeypatch)
    client, owner = await admin(app)
    async with aclosing(client):
        skill = await public_skill(client, "frozen-query")
        await client.put(f"/api/skill-installations/{skill['id']}")
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "/frozen-query use it", "frozen-query")
        changed = await client.put(
            f"/api/skills/{skill['id']}/file",
            json={
                "path": "SKILL.md",
                "revision": skill["revision"],
                "content": (
                    "---\nname: frozen-query\ndescription: Updated\n---\nNew body."
                ),
            },
        )
        assert changed.status_code == 200, changed.text
        await client.delete(f"/api/skill-installations/{skill['id']}")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        mine = await invoke(manager, task, "list_skills", {}, "mine-after-removal")
        assert mine["skills"] == []
        assert mine["current_task_skills"][0]["revision"] == skill["revision"]
        current = await invoke(
            manager, task, "list_skills", {"scope": "current"}, "frozen-list"
        )
        assert current["skills"][0]["available_in_current_task"]
        preview = await invoke(
            manager,
            task,
            "inspect_skill",
            {"id": skill["id"], "scope": "current"},
            "frozen-preview",
        )
        assert preview["revision"] == skill["revision"]
        assert preview["definition"]["content"] == "Return SKILL_V1."


@pytest.mark.parametrize(
    ("tools", "expected"),
    [(None, ["execution", "web"]), ([], []), (["collaboration"], ["collaboration"])],
)
async def test_authoring_defaults_and_edits_keep_explicit_tool_choices(
    app, monkeypatch, tools, expected
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author-defaults")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        args = dict(name="Helper", description="", instructions="Work")
        if tools is not None:
            args["tools"] = tools
        saved = await invoke(manager, task, "save_agent_draft", args, "create")
        assert saved["definition"]["tools"] == expected
        updated = await invoke(
            manager,
            task,
            "save_agent_draft",
            dict(
                id=saved["draft_id"],
                name="Helper",
                description="",
                instructions="Updated work",
            ),
            "edit",
        )
        assert updated["draft_id"] == saved["draft_id"]
        assert updated["definition"]["tools"] == expected


async def test_default_orchmesh_saves_owned_drafts_without_publishing(app, monkeypatch):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        assert task.definition["agent_authoring"]
        args = dict(
            name="Writing helper",
            description="Edit text",
            instructions="Edit faithfully",
            tools=[],
            skills=[],
            knowledge_ids=[],
        )
        saved = await invoke(manager, task, "save_agent_draft", args, "save")
        assert saved["kind"] == "orchmesh.agent-draft"
        assert await invoke(manager, task, "save_agent_draft", {}, "save") == saved
        listing = await invoke(manager, task, "list_agent_drafts", {}, "list")
        assert listing["agents"][0]["id"] == saved["draft_id"]
        updated = await invoke(
            manager,
            task,
            "save_agent_draft",
            {**args, "id": saved["draft_id"], "description": "Updated"},
            "update",
        )
        assert updated["definition"]["description"] == "Updated"
        async with app.state.db.sessions() as session:
            drafts = list(await session.scalars(select(AgentDefinition)))
            assert len(drafts) == 1
            assert drafts[0].owner_id == owner and drafts[0].published_version is None
        # The default assistant, even for an admin, never gains public Skill writes.
        exposed = {tool["name"] for tool in definitions(False, True, True, True)}
        assert {"save_agent_draft", "find_skill", "inspect_skill"} <= exposed
        assert "list_skills" not in exposed
        assert not {"import_skill", "edit_skill_file"} & exposed
        with pytest.raises(ValueError, match="Administrator"):
            await invoke(manager, task, "import_skill", {}, "public-write")


async def test_authoring_can_list_bind_and_preserve_shared_mcp_connections(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        connection = (
            await client.post(
                "/api/mcp",
                json={
                    "name": "research",
                    "url": "https://private.example/mcp",
                    "token": "private-author-key",
                },
            )
        ).json()
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an MCP agent", "author-mcp")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        available = await invoke(manager, task, "list_mcp_servers", {}, "list-mcps")
        assert available["mcps"][0]["id"] == connection["id"]
        assert "private-author-key" not in json.dumps(available)
        assert "private.example" not in json.dumps(available)
        args = {
            "name": "MCP helper",
            "description": "Research",
            "instructions": "Use the research MCP",
            "mcps": [{"id": connection["id"]}],
        }
        saved = await invoke(manager, task, "save_agent_draft", args, "create-mcp")
        assert saved["definition"]["mcps"] == args["mcps"]
        changed = {**args, "id": saved["draft_id"], "instructions": "Updated"}
        changed.pop("mcps")
        updated = await invoke(manager, task, "save_agent_draft", changed, "edit-mcp")
        assert updated["definition"]["mcps"] == args["mcps"]
        cleared = await invoke(
            manager, task, "save_agent_draft", {**changed, "mcps": []}, "clear-mcp"
        )
        assert cleared["definition"]["mcps"] == []


async def test_agent_authoring_checks_saved_task_and_resource_ownership(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        foreign = uuid.UUID((await other.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author")
        args = dict(name="Own", description="", instructions="Work", tools=[])
        async with app.state.db.sessions.begin() as session:
            session.add(
                Knowledge(
                    id="foreign-knowledge",
                    owner_id=foreign,
                    title="Private",
                    content="Secret",
                )
            )
            session.add(
                AgentDefinition(
                    id="foreign-agent", owner_id=foreign, name="Other", draft=args
                )
            )
            task = await session.get(Task, tid)
        with pytest.raises(ValueError, match="Knowledge"):
            await invoke(
                manager,
                task,
                "save_agent_draft",
                {**args, "knowledge_ids": ["foreign-knowledge"]},
                "foreign-k",
            )
        with pytest.raises(ValueError, match="ownership"):
            await invoke(
                manager,
                task,
                "save_agent_draft",
                {**args, "id": "foreign-agent"},
                "foreign-a",
            )
        for field, value in (
            ("version_id", "custom-version"),
            ("parent_id", "parent"),
            ("agent_id", "custom-agent"),
        ):
            async with app.state.db.sessions.begin() as session:
                row = await session.get(Task, tid)
                setattr(row, field, value)
            # The caller's old in-memory Task still claims it can author.
            with pytest.raises(ValueError, match="authoring unavailable"):
                await invoke(manager, task, "save_agent_draft", args, "forged-" + field)
            with pytest.raises(ValueError, match="authoring unavailable"):
                await invoke(manager, task, "list_agent_drafts", {}, "read-" + field)
            async with app.state.db.sessions.begin() as session:
                row = await session.get(Task, tid)
                setattr(row, field, "assistant-v1" if field == "version_id" else None)


def test_retired_builder_setting_does_not_replace_custom_assistant(tmp_path):
    from orchmesh.config import Settings

    path = tmp_path / "platform-prompts.json"
    values = {
        **DEFAULTS.model_dump(),
        "assistant": "My own assistant",
        "builder": "Legacy custom builder",
    }
    original = json.dumps(values)
    path.write_text(original)
    prompts = read_prompts(Settings(_env_file=None, data_dir=tmp_path))
    assert prompts.assistant == "My own assistant"
    assert "builder" not in prompts.model_dump()
    assert path.read_text() == original
