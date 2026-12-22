from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import configure, execute_tool

from orchmesh.platform.builtin_skills import ensure_builtins
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Task


async def test_skill_preview_uses_exact_names_and_reports_incorrect_ids(
    app, monkeypatch
):
    manager = configure(app)
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
    client = await authenticated(app)
    async with aclosing(client):
        import uuid

        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Which skills are available?", "preview")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        bound = next(
            item
            for item in task.definition["skills"]
            if item["name"] == "agent-creator"
        )
        incorrect_id = bound["id"] + "x"
        for scope in ("current", "mine", "catalog"):
            result = await execute_tool(
                manager,
                task,
                "inspect_skill",
                {"name": "agent-creator", "scope": scope},
                "name:" + scope,
            )
            assert result["id"] == bound["id"] and result["preview_only"]
            assert result["available_in_current_task"]
            for selectors in (
                {"id": incorrect_id},
                {"id": incorrect_id, "name": "agent-creator"},
            ):
                with pytest.raises(PlatformToolError) as failure:
                    await execute_tool(
                        manager,
                        task,
                        "inspect_skill",
                        {**selectors, "scope": scope},
                        "incorrect:" + scope,
                    )
                assert failure.value.code == "SKILL_NOT_FOUND_IN_SCOPE"
                assert "完整 ID" in failure.value.public_message
                assert "name" in failure.value.public_message
        with pytest.raises(PlatformToolError) as missing:
            await execute_tool(manager, task, "inspect_skill", {}, "missing-selector")
        assert missing.value.code == "SKILL_SELECTOR_REQUIRED"

        drafts = []
        for index in range(2):
            response = await client.post(
                "/api/skill-authoring/drafts",
                json={
                    "content": "---\nname: same-name\ndescription: Private\n---\nBody.",
                    "request_id": f"same-name-{index}",
                },
            )
            assert response.status_code == 200, response.text
            drafts.append(response.json())
        with pytest.raises(PlatformToolError) as ambiguous:
            await execute_tool(
                manager, task, "inspect_skill", {"name": "same-name"}, "ambiguous"
            )
        assert ambiguous.value.code == "AMBIGUOUS_SKILL_NAME"
        with pytest.raises(PlatformToolError, match="SKILL_NOT_SELECTED"):
            await execute_tool(
                manager, task, "inspect_skill", {"id": drafts[0]["id"]}, "exact-draft"
            )
