"""Reading authorized skills never implies permission to run code."""

import base64
import uuid
from contextlib import aclosing
from unittest.mock import Mock

import pytest
from conftest import authenticated
from scenarios import task_row
from toolkit import invoke, toolset

from orchmesh.platform.capabilities import authorize_invocation
from orchmesh.platform.coordination import Claim
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.turn import prepare
from orchmesh.storage import Skill, SkillRevision, Task


def package():
    return SkillRevision(
        id="v1",
        definition={
            "name": "test-skill",
            "invocation": {"userInvocable": True, "modelInvocable": False},
        },
        files={
            "SKILL.md": base64.b64encode(b"Private body").decode(),
            "scripts/example.py": base64.b64encode(b"print('sample')").decode(),
        },
    )


BINDING = {
    "id": "sample",
    "name": "test-skill",
    "revision": "v1",
    "description": "A skill",
}


@pytest.mark.parametrize(
    "bound,executing", [(False, False), (True, False), (False, True), (True, True)]
)
async def test_file_tools_follow_only_admitted_authority(app, bound, executing):
    service = app.state.manager
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        task = task_row(
            owner, cid, outcome=None, tools=["execution"] if executing else []
        )
        if bound:
            task.inputs.execution_spec["definition"]["skills"] = [BINDING]
        token = Claim.current(task)
        async with service.db.sessions.begin() as session:
            session.add_all(
                [
                    task,
                    package(),
                    Skill(
                        id="sample",
                        name="test-skill",
                        description="A skill",
                        source="test",
                        revision="v1",
                    ),
                ]
            )
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, token.task_id)
            prepared = await prepare(session, task, token)
        available = toolset(prepared).tools.keys()
        assert (
            not {"request_execution", "bash", "save_skill_draft", "save_agent_draft"}
            & available
        )
        assert ("test-skill" in prepared.material) == bound
        assert "Private body" not in prepared.instructions
        assert ("read" in available) == (bound or executing)
        for name in ("run_command", "write", "edit", "present"):
            assert (name in available) == executing
        service.sandboxes.workspace = Mock(side_effect=AssertionError("No VM"))
        if bound:
            args = {"path": "/skills/test-skill/SKILL.md"}
            assert "Private body" in await invoke(service, token, "read", args, "read")
            script = "/skills/test-skill/scripts/example.py"
            for tool, args, expected in [
                ("glob", {"pattern": "*.py"}, script),
                (
                    "grep",
                    {"pattern": "^print", "include_glob": "*.py"},
                    f"{script}:1:print('sample')",
                ),
                ("grep", {"pattern": "print", "include_glob": "*.md"}, "No matches"),
            ]:
                matches = await invoke(
                    service,
                    token,
                    tool,
                    {"path": "/skills", **args},
                    "search",
                )
                assert matches == expected
        if not executing:
            for tool, pattern in [("grep", "print"), ("glob", "*.py")]:
                if bound:
                    assert "example.py" in await invoke(
                        service, token, tool, {"pattern": pattern}, turn=prepared
                    )
                else:
                    with pytest.raises(PlatformToolError, match="EXECUTION_DENIED"):
                        await invoke(service, token, tool, {"pattern": pattern})
        with pytest.raises(PlatformToolError):
            await invoke(
                service, token, "read", {"path": "/skills/private/SKILL.md"}, "refused"
            )
        if not executing:
            for name, args in [
                ("run_command", {"command": "true"}),
                ("write", {"path": "x", "content": "y"}),
                ("edit", {"path": "x", "old_text": "y", "new_text": "z"}),
                ("present", {"files": [{"path": "x"}]}),
            ]:
                with pytest.raises(PlatformToolError, match="EXECUTION_DENIED"):
                    await invoke(service, token, name, args, "no")
        service.sandboxes.workspace.assert_not_called()


@pytest.mark.parametrize(
    "text,allowed",
    [
        (None, False),
        ("do /test-skill please", True),
        ("test-skill", False),
        ("x/test-skill", False),
        ("/test-skill-a", False),
    ],
)
async def test_manual_skills_require_an_explicit_user_invocation(app, text, allowed):
    async with app.state.db.sessions.begin() as session:
        session.add(package())
        definition = {"skills": [BINDING]}
        await authorize_invocation(session, definition, text)
        assert bool(definition["skills"]) == allowed
