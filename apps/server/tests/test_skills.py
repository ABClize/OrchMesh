import base64
import io
import zipfile
from contextlib import aclosing
from unittest.mock import Mock

import pytest
from conftest import authenticated
from scenarios import admit, configure, execute_tool, staged_packages, start
from test_model_settings import admin
from test_models import profiles
from toolkit import all_tools, toolset

from orchmesh.platform.coordination import Claim
from orchmesh.platform.publication import freeze_definition
from orchmesh.platform.turn import prepare
from orchmesh.storage import AgentDefinition, AgentVersion, Skill, SkillRevision, Task


def bundle(body="Return SKILL_V1.", name="business-proof"):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        z.writestr(
            "proof/SKILL.md",
            f"---\nname: {name}\ndescription: Business proof\n---\n{body}",
        )
        z.writestr("proof/scripts/proof.py", 'print("SCRIPT_V1")')
    return stream.getvalue()


async def test_skill_lookup_pages_metadata_and_long_previews_without_other_bindings(
    app,
):
    manager = configure(app)
    client, owner = await admin(app)
    async with aclosing(client):
        body = "大" * 5000 + "end-of-preview"
        package = io.BytesIO(bundle(body, "a-large"))
        with zipfile.ZipFile(package, "a") as archive:
            for i in range(25):
                archive.writestr(
                    f"proof/assets/file-{i:02}.txt", "hidden asset content"
                )
        for data in (package.getvalue(), bundle(name="other-skill")):
            response = await client.post(
                "/api/skills/upload", files={"file": ("proof.zip", data)}
            )
            assert response.status_code == 200, response.text
            skill = response.json()
            await client.put(f"/api/skill-installations/{skill['id']}")
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "/a-large /other-skill Inspect", "pages")
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        for scope in ("mine", "current", "catalog"):
            page = await execute_tool(
                manager, task, "find_skill", {"scope": scope, "limit": 1}, scope
            )
            assert page["total"] == 2 and page["next_offset"] == 1
            assert page["skills"][0]["available_in_current_task"]
            assert "other-skill" not in str(page) and "current_task_skills" not in page
            assert "end-of-preview" not in str(page)
        first = await execute_tool(
            manager, task, "inspect_skill", {"name": "a-large"}, "first"
        )
        assert "other-skill" not in str(first) and "end-of-preview" not in str(first)
        assert "hidden asset content" not in str(first)
        second = await execute_tool(
            manager,
            task,
            "inspect_skill",
            {
                "id": first["id"],
                "file_offset": first["next_file_offset"],
                "content_offset": first["next_content_offset"],
            },
            "second",
        )
        assert first["definition"]["content"] + second["definition"]["content"] == body
        assert len(set(first["files"] + second["files"])) == 27
        assert (
            second["next_file_offset"] is None and second["next_content_offset"] is None
        )


async def test_skill_permissions_binding_and_immutable_tasks(app, tmp_path):
    client, owner = await admin(app)
    other = await authenticated(app, "two@example.com")
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(client), aclosing(other):
        files = {"file": ("proof.zip", bundle(), "application/zip")}
        assert (await other.post("/api/skills/upload", files=files)).status_code == 403
        uploaded = await client.post("/api/skills/upload", files=files)
        assert uploaded.status_code == 200, uploaded.text
        skill = uploaded.json()
        assert (await client.post("/api/skills/upload", files=files)).status_code == 422
        detail = (await other.get("/api/skills/" + skill["id"])).json()
        assert (
            base64.b64decode(detail["files"]["scripts/proof.py"])
            == b'print("SCRIPT_V1")'
        )
        binding = {"id": skill["id"], "revision": skill["revision"]}
        definition = dict(
            name="Proof", instructions="Use business-proof", skills=[binding]
        )
        agent = (await client.post("/api/agents", json=definition)).json()
        assert (
            await other.put(
                "/api/agents/" + agent["id"],
                json={**definition, "expected_revision": agent["revision"]},
            )
        ).status_code == 404
        cid = (
            await client.post(
                "/api/conversations",
                json={"agent_id": agent["id"], "trial_revision": agent["revision"]},
            )
        ).json()["id"]
        # Existing task uses the same admission path as browser execution.
        task_id = await app.state.manager.admit(owner, cid, "proof", "proof")
        changed = await client.put(
            "/api/skills/" + skill["id"] + "/file",
            json={
                "path": "SKILL.md",
                "revision": skill["revision"],
                "content": (
                    "---\nname: business-proof\ndescription: Business proof\n"
                    "---\nReturn SKILL_V2."
                ),
            },
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["revision"] != skill["revision"]
        old = (
            await client.get(f"/api/skills/{skill['id']}?revision={skill['revision']}")
        ).json()
        assert old["revision"] == skill["revision"]
        assert old["definition"]["content"] == "Return SKILL_V1."
        assert old["used_by"] == [{"id": agent["id"], "name": "Proof"}]
        assert (
            await client.get(f"/api/skills/{skill['id']}?revision=missing")
        ).status_code == 404
        assert (await other.get(f"/api/skills/{skill['id']}")).json()["used_by"] == []
        stale = await client.put(
            "/api/skills/" + skill["id"] + "/file",
            json={
                "path": "SKILL.md",
                "revision": skill["revision"],
                "content": "stale",
            },
        )
        assert stale.status_code == 422
        async with app.state.db.sessions() as s:
            task = await s.get(Task, task_id)
            assert task.definition["skills"][0]["revision"] == skill["revision"]
            loaded = await staged_packages(
                s, task.definition["skills"], tmp_path / "restored"
            )
            assert loaded[0]["content"] == "Return SKILL_V1."
            record = await s.get(AgentDefinition, agent["id"])
            assert (await freeze_definition(s, record))["skills"][0][
                "revision"
            ] == skill["revision"]
        async with app.state.db.sessions.begin() as s:
            record = await s.get(AgentDefinition, agent["id"])
            published = AgentVersion(
                id="skill-preview-published",
                agent_id=agent["id"],
                definition=await freeze_definition(s, record),
            )
            s.add(published)
            record.published_version = published.id
        updated_definition = {
            **definition,
            "skills": [{"id": skill["id"], "revision": changed.json()["revision"]}],
        }
        saved = await client.put(
            "/api/agents/" + agent["id"],
            json={**updated_definition, "expected_revision": record.revision},
        )
        assert saved.status_code == 200, saved.text
        async with app.state.db.sessions() as s:
            record = await s.get(AgentDefinition, agent["id"])
            published = await s.get(AgentVersion, record.published_version)
            assert record.draft["skills"][0]["revision"] == changed.json()["revision"]
            assert published.definition["skills"][0]["revision"] == skill["revision"]
            turn = await prepare(s, task, Claim.current(task))
        exposed = toolset(turn).tools.keys()
        assert not {"find_skill", "import_skill", "edit_skill_file"} & exposed
        with pytest.raises(ValueError, match="authoring unavailable"):
            await execute_tool(app.state.manager, task, "find_skill", {}, "forged")


async def test_skill_delete_permissions_conflicts_and_immutable_bundles(app, tmp_path):
    client, _ = await admin(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        item = (
            await client.post(
                "/api/skills/upload", files={"file": ("proof.zip", bundle())}
            )
        ).json()
        path = f"/api/skills/{item['id']}"
        binding = {"id": item["id"], "revision": item["revision"]}
        # Publication and admitted Tasks retain immutable bundles, not the catalog row.
        async with app.state.db.sessions.begin() as session:
            session.add(
                AgentVersion(
                    id="retained-version",
                    agent_id="historical-agent",
                    definition={"skills": [binding]},
                )
            )
        assert (
            await other.delete(path, params={"revision": item["revision"]})
        ).status_code == 403
        assert (
            await client.delete(path, params={"revision": "stale"})
        ).status_code == 409
        assert (await client.get(path)).status_code == 200
        removed = await client.delete(path, params={"revision": item["revision"]})
        assert removed.status_code == 200, removed.text
        assert (await client.get(path)).status_code == 404
        assert (await client.get("/api/skills")).json() == []
        assert (
            await client.delete(path, params={"revision": item["revision"]})
        ).status_code == 404
        async with app.state.db.sessions() as session:
            assert await session.get(Skill, item["id"]) is None
            assert await session.get(SkillRevision, item["revision"]) is not None
            version = await session.get(AgentVersion, "retained-version")
            loaded = await staged_packages(
                session, version.definition["skills"], tmp_path / "after-delete"
            )
            assert loaded[0]["content"] == "Return SKILL_V1."
        # The name is reusable without deleting or mutating the original bundle.
        replacement = (
            await client.post(
                "/api/skills/upload", files={"file": ("proof.zip", bundle())}
            )
        ).json()
        assert replacement["id"] != item["id"]
        assert replacement["revision"] == item["revision"]


async def test_skill_delete_requires_unbinding_active_drafts_including_other_owners(
    app,
):
    client, _ = await admin(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        item = (
            await client.post(
                "/api/skills/upload", files={"file": ("proof.zip", bundle())}
            )
        ).json()
        path = f"/api/skills/{item['id']}"
        definition = {
            "name": "Other owner's draft",
            "instructions": "Use proof",
            "skills": [{"id": item["id"], "revision": item["revision"]}],
        }
        agent = (await other.post("/api/agents", json=definition)).json()
        blocked = await client.delete(path, params={"revision": item["revision"]})
        assert blocked.status_code == 409
        assert agent["name"] in blocked.json()["detail"]
        assert (await client.get(path)).json()["used_by"] == [
            {"id": agent["id"], "name": agent["name"]}
        ]
        assert (
            await other.put(
                f"/api/agents/{agent['id']}",
                json={
                    **definition,
                    "skills": [],
                    "expected_revision": agent["revision"],
                },
            )
        ).status_code == 200
        archived = (await other.post("/api/agents", json=definition)).json()
        assert (
            await other.delete(
                f"/api/agents/{archived['id']}",
                params={"expected_revision": archived["revision"]},
            )
        ).status_code == 200
        assert (await client.get(path)).json()["used_by"] == []
        assert (
            await client.delete(path, params={"revision": item["revision"]})
        ).status_code == 200
        assert (await other.post("/api/agents", json=definition)).status_code == 422


async def test_skill_zip_paths_and_format(app):
    client, _ = await admin(app)
    async with aclosing(client):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            z.writestr("../outside", "oops")
            z.writestr("SKILL.md", "bad")
        assert (
            await client.post(
                "/api/skills/upload", files={"file": ("bad.zip", stream.getvalue())}
            )
        ).status_code == 422
        assert (
            await client.post(
                "/api/skills/upload", files={"file": ("bad.md", b"No frontmatter")}
            )
        ).status_code == 422


async def test_disabled_skills_and_builder_admin_boundary(app):

    client, owner = await admin(app)
    other = await authenticated(app, "two@example.com")
    manager = app.state.manager
    manager.settings.models = profiles()
    manager.client = Mock()
    async with aclosing(client), aclosing(other):
        uploaded = (
            await client.post(
                "/api/skills/upload", files={"file": ("proof.zip", bundle())}
            )
        ).json()
        assert (
            await other.post("/api/conversations", json={"creator": True})
        ).status_code == 422
        cid = (await other.post("/api/conversations")).json()["id"]
        import uuid

        user_id = uuid.UUID((await other.get("/api/me")).json()["id"])
        tid = await manager.admit(user_id, cid, "builder", "builder")
        async with app.state.db.sessions() as s:
            task = await s.get(Task, tid)
            turn = await prepare(s, task, Claim.current(task))
            assert "import_skill" not in toolset(turn).tools
        assert (
            await execute_tool(
                manager, task, "find_skill", {"query": "business"}, "list"
            )
        )["skills"]
        assert (
            await other.put(
                "/api/skills/" + uploaded["id"] + "/state",
                json={"enabled": False, "revision": uploaded["revision"]},
            )
        ).status_code == 403
        assert (
            await client.put(
                "/api/skills/" + uploaded["id"] + "/state",
                json={"enabled": False, "revision": uploaded["revision"]},
            )
        ).status_code == 200
        definition = {
            "name": "Blocked",
            "instructions": "No binding",
            "skills": [{"id": uploaded["id"], "revision": uploaded["revision"]}],
        }
        assert (await client.post("/api/agents", json=definition)).status_code == 422
        async with app.state.db.sessions() as s:
            loaded = await staged_packages(
                s, definition["skills"], manager.settings.data_dir / "old-task"
            )
            assert loaded[0]["content"] == "Return SKILL_V1."


async def test_harness_invocation_policy_and_task_catalog_isolation(app, tmp_path):
    client, _ = await admin(app)
    async with aclosing(client):
        text = (
            "---\nname: manual-only\ndescription: Explicit only\n"
            "disable-model-invocation: true\ncontext: fork\n---\nManual instructions"
        )
        result = await client.post(
            "/api/skills/upload", files={"file": ("SKILL.md", text.encode())}
        )
        assert result.status_code == 200, result.text
        item = result.json()
        detail = (await client.get("/api/skills/" + item["id"])).json()
        assert detail["definition"]["invocation"]["modelInvocable"] is False
        assert detail["definition"]["warnings"]
        async with app.state.db.sessions() as s:
            assert await staged_packages(s, [], tmp_path / "unbound") == []
            bound = await staged_packages(
                s,
                [{"id": item["id"], "revision": item["revision"]}],
                tmp_path / "bound",
            )
            assert [v["name"] for v in bound] == ["manual-only"]


async def test_model_receives_constrained_tools_without_internal_authority(app):
    from jsonschema import Draft202012Validator
    from pydantic_ai import Agent
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from orchmesh.platform.dependencies import RunDeps

    async def model(messages, info):
        schemas = {t.name: t.parameters_json_schema for t in info.function_tools}
        for schema in schemas.values():
            Draft202012Validator.check_schema(schema)
            assert not {"ctx", "token", "owner_id", "writer_epoch", "key"} & (
                schema["properties"].keys()
            )
        assert {"save_skill_draft", "wait_for_tasks", "run_command"} <= schemas.keys()
        search = schemas["find_skill"]["properties"]
        assert search["limit"]["minimum"] == 1
        assert search["limit"]["maximum"] == 50
        assert search["offset"]["minimum"] == 0
        assert search["query"]["maxLength"] == 200
        assert search["scope"]["default"] == "catalog"
        draft = Draft202012Validator(schemas["save_agent_draft"])
        assert draft.is_valid({"id": "draft", "mcps": []})
        assert not draft.is_valid({"id": "draft", "mcps": None})
        assert not draft.is_valid({"mcps": [{"id": "m", "token": "forged"}]})
        assert not draft.is_valid({"skills": [{"id": "s"}]})
        return ModelResponse(parts=[TextPart("checked")])

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
    turn = all_tools(await start(manager, tid))
    agent = Agent(FunctionModel(model), deps_type=RunDeps, toolsets=[toolset(turn)])
    assert (await agent.run("Inspect", deps=RunDeps(manager, turn))).output == "checked"
