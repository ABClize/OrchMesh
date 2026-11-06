"""Rejected bundles give actionable official diagnostics without echoing input."""

from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from sqlalchemy import select
from test_session_lifecycle import admit, configure

import orchmesh.platform.skills as skill_module
from orchmesh.platform.skills import subprocess_json
from orchmesh.platform.tool_errors import PlatformToolError, tool_error_message
from orchmesh.platform.tools import invoke
from orchmesh.storage import SkillDraft, Task
from orchmesh.workspace_access import read_tree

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
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, tid = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            task.sandbox = True
        work = manager.sandboxes.workspace(task)
        folder = work / "proof"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(content)

        async def export_directory(task_id, relative, limit):
            assert task_id == tid
            return read_tree(work, relative, limit)

        monkeypatch.setattr(manager.sandboxes, "read_directory", export_directory)
        with pytest.raises(PlatformToolError) as failure:
            await invoke(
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
        result = await invoke(
            manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "fixed"
        )
        assert result["status"] == "draft"
        assert (
            await invoke(
                manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "fixed"
            )
            == result
        )
        async with manager.db.sessions() as session:
            assert len(list(await session.scalars(select(SkillDraft)))) == 1


@pytest.mark.parametrize("code", ["SKILL_METADATA_REQUIRED", "unknown-" + CANARY])
async def test_only_allowlisted_probe_codes_cross_process_boundary(
    app, monkeypatch, code
):
    import json

    process = Mock(
        returncode=2,
        communicate=AsyncMock(
            return_value=(
                json.dumps(
                    {
                        "kind": "orchmesh.skill-validation-error",
                        "code": code,
                        "message": CANARY,
                    }
                ).encode(),
                CANARY.encode(),
            )
        ),
    )
    monkeypatch.setattr(
        skill_module.asyncio, "create_subprocess_exec", AsyncMock(return_value=process)
    )
    with pytest.raises(ValueError) as failure:
        await subprocess_json(app.state.manager.settings, "skill-probe.mjs", "/unused")
    assert CANARY not in tool_error_message(failure.value)
    if code == "SKILL_METADATA_REQUIRED":
        assert isinstance(failure.value, PlatformToolError)
        assert failure.value.code == code
    else:
        assert not isinstance(failure.value, PlatformToolError)
