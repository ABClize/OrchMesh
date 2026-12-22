from contextlib import aclosing
from dataclasses import replace

import pytest
from conftest import authenticated
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from scenarios import admit, configure, execute_tool, start
from test_agent_mcp import connection
from test_model_settings import admin
from test_skill_installations import public_skill
from toolkit import all_tools, invoke

from orchmesh.platform.builtin_skills import bundles
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.tools import capabilities
from orchmesh.storage import AgentDefinition, Knowledge, Task


async def test_agent_partial_edits_preserve_resources_and_bad_ids_do_not_create(
    app,
):
    manager = configure(app)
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
        created = await execute_tool(manager, task, "save_agent_draft", args, "create")
        edited = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                "id": created.return_value["draft_id"],
                "expected_revision": created.return_value["revision"],
                "description": "Changed",
            },
            "edit",
        )
        assert edited.metadata["agent_card"]["definition"] == {
            **created.metadata["agent_card"]["definition"],
            "description": "Changed",
        }
        with pytest.raises(PlatformToolError) as missing:
            await execute_tool(
                manager, task, "save_agent_draft", {**args, "id": "wrong-id"}, "wrong"
            )
        assert missing.value.code == "AGENT_DRAFT_NOT_FOUND"
        async with app.state.db.sessions() as session:
            assert await session.get(AgentDefinition, "wrong-id") is None
        cleared = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                "id": created.return_value["draft_id"],
                "expected_revision": edited.return_value["revision"],
                "skills": [],
                "knowledge_ids": [],
                "mcps": [],
            },
            "clear",
        )
        assert (
            cleared.metadata["agent_card"]["definition"]["instructions"]
            == args["instructions"]
        )
        assert all(
            cleared.metadata["agent_card"]["definition"][key] == []
            for key in ("skills", "knowledge_ids", "mcps")
        )
        minimal = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {"name": "Minimal", "instructions": "Work"},
            "minimal",
        )
        assert minimal.metadata["agent_card"]["definition"]["description"] == ""


async def test_invalid_tool_arguments_explain_fields_without_echoing_content(
    app,
):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        turn = replace(
            all_tools(token),
            creators={"agent-creator": bundles()["agent-creator"]["revision"]},
            preload=("authoring", "collaboration"),
        )
        deps = RunDeps(manager, turn)

        async def respond(messages, info):
            if len(messages) == 1:
                return ModelResponse([ToolCallPart(name, args, "bad")])
            feedback = messages[-1].parts[0]
            assert feedback.outcome == "retried"
            assert field in str(feedback.content)
            assert marker not in str(feedback.content)
            return ModelResponse([TextPart("corrected")])

        agent = Agent(
            FunctionModel(respond),
            deps_type=RunDeps,
            capabilities=capabilities(),
        )
        marker = "private-argument-must-not-be-echoed"
        for name, args, field in (
            (
                "save_agent_draft",
                {"name": "Helper", "instructions": "Work", "tools": [marker]},
                "tools",
            ),
            ("find_skill", {"limit": 51, "query": marker}, "limit"),
            ("find_skill", {marker: "unknown argument"}, "<field>"),
            ("wait_for_tasks", {"task_ids": []}, "task_ids"),
        ):
            result = await agent.run("Check", deps=deps)
            assert result.output == "corrected"
        empty = await invoke(manager, token, "search_knowledge", {"query": "proof"})
        assert empty["sources"] == [] and empty["searched_documents"] == 0
        assert empty["reason"] == "no_authorized_knowledge"
        assert "尚未进行内容匹配" in empty["message"]


async def test_collaboration_errors_give_the_next_valid_action(app):
    from test_task_coordination import series

    from orchmesh.platform.lifecycle import advance
    from orchmesh.platform.pauses import Action, pause

    async with aclosing(await authenticated(app)) as client:
        manager, parent = await series(app, client, 0)
        for name, args, code, recovery in [
            (
                "get_task_result",
                {"task_id": "unrelated"},
                "TASK_UNAVAILABLE",
                "list_agent_tasks",
            ),
            (
                "start_agent_task",
                {
                    "agent_id": "missing",
                    "task": "Work",
                    "delivery": "report",
                },
                "AGENT_UNAVAILABLE",
                "discover_agents",
            ),
        ]:
            with pytest.raises(PlatformToolError) as failure:
                await invoke(manager, parent, name, args, name)
            assert failure.value.code == code
            assert recovery in failure.value.public_message
        async with manager.db.sessions.begin() as session:
            pid = await pause(
                session,
                parent,
                [Action("loop", "wait", {"task_ids": [parent.task_id], "mode": "any"})],
            )
        async with manager.db.sessions.begin() as session:
            next_turn = await advance(session, manager, parent.task_id, pid)
            assert "循环" in next_turn.results["loop"]["error"]
