from contextlib import aclosing

import pytest
from conftest import authenticated
from test_agent_mcp import connection
from test_model_settings import admin
from test_session_lifecycle import configure
from test_skill_installations import public_skill

from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.tools import invoke
from orchmesh.storage import AgentDefinition, Knowledge, Task


async def test_agent_partial_edits_preserve_resources_and_bad_ids_do_not_create(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client, owner = await admin(app)
    async with aclosing(client):
        skill = await public_skill(client)
        mcp = await connection(client, "research")
        async with app.state.db.sessions.begin() as session:
            session.add(
                Knowledge(id="source", owner_id=owner, title="Source", content="Proof")
            )
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Edit my agent", "partial-edit")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        args = {
            "name": "Helper",
            "description": "Original",
            "instructions": "Original instructions",
            "tools": [],
            "skills": [{"id": skill["id"], "revision": skill["revision"]}],
            "knowledge_ids": ["source"],
            "mcps": [{"id": mcp["id"]}],
        }
        created = await invoke(manager, task, "save_agent_draft", args, "create")
        edited = await invoke(
            manager,
            task,
            "save_agent_draft",
            {"id": created["draft_id"], "description": "Changed"},
            "edit",
        )
        assert edited["definition"] == {
            **created["definition"],
            "description": "Changed",
        }
        with pytest.raises(PlatformToolError) as missing:
            await invoke(
                manager, task, "save_agent_draft", {**args, "id": "wrong-id"}, "wrong"
            )
        assert missing.value.code == "AGENT_DRAFT_NOT_FOUND"
        async with app.state.db.sessions() as session:
            assert await session.get(AgentDefinition, "wrong-id") is None
        cleared = await invoke(
            manager,
            task,
            "save_agent_draft",
            {"id": created["draft_id"], "skills": [], "knowledge_ids": [], "mcps": []},
            "clear",
        )
        assert cleared["definition"]["instructions"] == args["instructions"]
        assert all(
            cleared["definition"][key] == []
            for key in ("skills", "knowledge_ids", "mcps")
        )
        minimal = await invoke(
            manager,
            task,
            "save_agent_draft",
            {"name": "Minimal", "instructions": "Work"},
            "minimal",
        )
        assert minimal["definition"]["description"] == ""


async def test_invalid_tool_arguments_explain_fields_without_echoing_content(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        import uuid

        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(
            owner, cid, "Invalid parameters", "invalid-parameters"
        )
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        marker = "private-argument-must-not-be-echoed"
        for index, (name, args, field) in enumerate(
            (
                (
                    "save_agent_draft",
                    {"name": "Helper", "instructions": "Work", "tools": [marker]},
                    "tools",
                ),
                ("find_skill", {"limit": 51, "query": marker}, "limit"),
                ("find_skill", {marker: "unknown argument"}, "<field>"),
            )
        ):
            with pytest.raises(PlatformToolError) as invalid:
                await invoke(manager, task, name, args, f"invalid-{index}")
            assert invalid.value.code == "INVALID_TOOL_ARGUMENTS"
            assert field in invalid.value.public_message
            assert marker not in str(invalid.value)
        empty = await invoke(
            manager, task, "search_knowledge", {"query": "proof"}, "empty-knowledge"
        )
        assert empty["sources"] == [] and empty["searched_documents"] == 0
        assert empty["reason"] == "no_authorized_knowledge"
        assert "尚未进行内容匹配" in empty["message"]


async def test_collaboration_errors_give_the_next_valid_action(app):
    from test_async_collaboration import seed

    parent, _ = await seed(app)
    manager = app.state.manager
    for index, (name, args, code, recovery) in enumerate(
        (
            (
                "wait_for_tasks",
                {"task_ids": []},
                "TASK_IDS_REQUIRED",
                "list_agent_tasks",
            ),
            (
                "wait_for_tasks",
                {"task_ids": ["root"]},
                "COLLABORATION_WAIT_CYCLE",
                "ancestor",
            ),
            (
                "get_task_result",
                {"task_id": "foreign"},
                "TASK_UNAVAILABLE",
                "list_agent_tasks",
            ),
            (
                "start_agent_task",
                {"agent_id": "missing", "task": "Work", "work_key": "new-key"},
                "AGENT_UNAVAILABLE",
                "discover_agents",
            ),
        )
    ):
        with pytest.raises(PlatformToolError) as failure:
            await invoke(manager, parent, name, args, f"recoverable-{index}")
        assert failure.value.code == code
        assert recovery in failure.value.public_message
