import json
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from sqlalchemy import select
from test_session_lifecycle import configure

from orchmesh.platform.tools import definitions, invoke
from orchmesh.prompt_settings import DEFAULTS, read_prompts
from orchmesh.storage import AgentDefinition, Knowledge, Task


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
        assert {"save_agent_draft", "list_skills", "inspect_skill"} <= exposed
        assert not {"import_skill", "edit_skill_file"} & exposed
        with pytest.raises(ValueError, match="Administrator"):
            await invoke(manager, task, "import_skill", {}, "public-write")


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
