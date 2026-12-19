"""Rejected bundles give actionable official diagnostics without echoing input."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import admit, configure, execute_tool, provide_export
from sqlalchemy import select

from orchmesh.platform.tool_errors import PlatformToolError, tool_error_message
from orchmesh.storage import SkillDraft, Task

CANARY = "private-content-must-not-appear"


@pytest.mark.parametrize(
    "content,code,hint",
    [
        (CANARY, "SKILL_FRONTMATTER_REQUIRED", "---"),
        (
            "---\nname: validation-proof\n---\n" + CANARY,
            "SKILL_METADATA_REQUIRED",
            "description",
        ),
        (
            "---\nname: validation-proof\ndescription: [" + CANARY + "\n---\nBody",
            "SKILL_YAML_INVALID",
            "YAML",
        ),
        (
            "---\nname: PRIVATE_NAME\ndescription: " + CANARY + "\n---\nBody",
            "SKILL_NAME_INVALID",
            "name",
        ),
        (
            "---\nname: validation-proof\ndescription: "
            + CANARY
            + "\nuser-invocable: not-a-boolean\n---\nBody",
            "SKILL_INVOCATION_INVALID",
            "user-invocable",
        ),
    ],
)
async def test_failed_save_explains_safe_reason_and_can_be_repaired_once(
    app, monkeypatch, content, code, hint
):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, tid = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
        work = provide_export(monkeypatch, manager, tid)
        folder = work / "proof"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(content)

        with pytest.raises(PlatformToolError) as failure:
            await execute_tool(
                manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "bad"
            )
        assert failure.value.code == code
        message = tool_error_message(failure.value)
        assert hint in message and "SKILL.md" in message
        assert CANARY not in message and "PRIVATE_NAME" not in message
        assert str(work) not in message and "Traceback" not in message
        async with manager.db.sessions() as session:
            assert not list(await session.scalars(select(SkillDraft)))

        (folder / "SKILL.md").write_text(
            "---\nname: validation-proof\ndescription: Repaired\n---\nBody"
        )
        result = await execute_tool(
            manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "fixed"
        )
        assert result["status"] == "draft"
        assert (
            await execute_tool(
                manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "fixed"
            )
            == result
        )
        async with manager.db.sessions() as session:
            assert len(list(await session.scalars(select(SkillDraft)))) == 1
