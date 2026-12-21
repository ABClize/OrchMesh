"""Test in an archive, copied to apps/server/tests/test_resource_skills.py."""

import base64
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from orchmesh.platform.agent import prepare
from orchmesh.platform.coordination import delegate
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.workspace_tools import invoke
from orchmesh.storage import Task
from scenarios import complete, configure, start
from test_model_settings import admin
from test_skill_authoring import content, create
from test_skill_installations import public_skill


def ref(skill):
    return {k: skill[k] for k in ("id", "revision")}


async def run(client, aid=None, text="work", status=202, **kwargs):
    data = (await client.post("/api/conversations", json={"agent_id": aid})).json()
    assert "id" in data, data
    result = await client.post(
        f"/api/conversations/{data['id']}/runs", json={"text": text, **kwargs}
    )
    assert result.status_code == status, result.text
    return result.json().get("id")


async def publish(client, agent, status=200):
    result = await client.post(f"/api/agents/{agent}/publish", json={"confirm": True})
    assert result.status_code == status, result.text


async def definition(service, tid):
    async with service.db.sessions() as session:
        task = await session.get(Task, tid)
        return task.definition


async def test_catalog_and_tasks(app):
    service = configure(app)
    one, _ = await admin(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        v1 = await public_skill(one, "quoted-skill")
        path = "/api/skills/" + v1["id"]
        aid_def = {
            "name": "QA",
            "instructions": "work",
            "tools": [],
            "skills": [ref(v1)],
        }
        aid = (await one.post("/api/agents", json=aid_def)).json()["id"]
        trial = await run(one, "draft:" + aid)
        await complete(service, trial)
        await publish(one, aid)
        await run(two, None, "/quoted-skill", 422)
        assert (await two.get("/api/skill-installations")).json() == []
        old = await run(two, aid, "/quoted-skill")
        token = await start(service, old)
        v2 = (
            await one.put(
                path + "/file",
                json={
                    "path": "SKILL.md",
                    "content": content("SKILL_V2", "quoted-skill"),
                    "revision": v1["revision"],
                },
            )
        ).json()
        assert v2["revision"] != v1["revision"]
        assert (
            await two.put("/api/skill-installations/" + v1["id"])
        ).status_code == 200
        current = await run(two, None, "/quoted-skill")
        fixed = await run(two, aid)
        assert (await definition(service, current))["skills"][0]["revision"] == v2[
            "revision"
        ]
        assert (await definition(service, fixed))["skills"][0]["revision"] == v1[
            "revision"
        ]
        assert (
            await two.delete("/api/skill-installations/" + v1["id"])
        ).status_code == 200
        assert (
            await one.put("/api/agents/" + aid, json={**aid_def, "skills": []})
        ).status_code == 200
        assert (await definition(service, await run(two, aid)))["skills"][0][
            "revision"
        ] == v1["revision"]
        assert (
            await one.put(
                path + "/state", json={"enabled": False, "revision": v2["revision"]}
            )
        ).status_code == 200
        await run(two, aid, status=422)
        assert b"SKILL_V1" in base64.b64decode(
            (await two.get(path, params={"revision": v1["revision"]})).json()["files"][
                "SKILL.md"
            ]
        )
        read = {"path": "/skills/quoted-skill/SKILL.md"}
        assert "SKILL_V1" in await invoke(service, token, "read", read, "read1")
        assert (
            await one.delete(path, params={"revision": v2["revision"]})
        ).status_code == 200
        await run(two, aid, status=422)
        assert "SKILL_V1" in await invoke(service, token, "read", read, "read2")
        assert (await two.get(path)).status_code == 404


async def test_manual_only(app):
    service = configure(app)
    one, _ = await admin(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        data = (
            b"---\nname: manual-test\ndescription: Manual only\n"
            b"disable-model-invocation: true\nallowed-tools: Bash\n---\nMANUAL"
        )
        skill = (
            await one.post("/api/skills/upload", files={"file": ("SKILL.md", data)})
        ).json()
        detail = (await one.get("/api/skills/" + skill["id"])).json()
        assert any("allowed-tools" in w for w in detail["definition"]["warnings"])
        assert not detail["definition"]["invocation"]["modelInvocable"]
        fixed = await public_skill(one, "auto-test")
        aid = (
            await one.post(
                "/api/agents",
                json={
                    "name": "QA",
                    "instructions": "work",
                    "tools": [],
                    "skills": [ref(skill), ref(fixed)],
                },
            )
        ).json()["id"]
        trial = await run(one, "draft:" + aid)
        assert [s["name"] for s in (await definition(service, trial))["skills"]] == [
            "auto-test"
        ]
        await complete(service, trial)
        await publish(one, aid, 409)
        trial = await run(one, "draft:" + aid, "/manual-test", skills=[ref(skill)])
        await complete(service, trial)
        await publish(one, aid, 409)
        trial = await run(one, "draft:" + aid, "/manual-test")
        await complete(service, trial)
        await publish(one, aid)
        private = await create(two, "PRIVATE_TRIAL", "private-test")
        failed = await two.post(
            "/api/agents",
            json={"name": "QA", "instructions": "test", "skills": [ref(private)]},
        )
        assert failed.status_code == 422
        explicit = {"kind": "draft", **ref(private)}
        task = await run(two, aid, "/manual-test /private-test", skills=[explicit])
        assert {s["name"] for s in (await definition(service, task))["skills"]} == {
            "private-test",
            "manual-test",
            "auto-test",
        }
        parent = await run(two, None, "/private-test", skills=[explicit])
        parent_token = await start(service, parent)
        child = (
            await delegate(
                service,
                parent_token,
                "test",
                aid,
                "/manual-test /private-test",
                "order",
            )
        )["task_id"]
        assert [s["name"] for s in (await definition(service, child))["skills"]] == [
            "auto-test"
        ]
        token = await start(service, child)
        async with service.db.sessions() as session:
            prepared = await prepare(session, await session.get(Task, child), token)
            assert not any(t["name"] == "run_command" for t in prepared.catalog)
        for name in ("private-test", "manual-test"):
            with pytest.raises(PlatformToolError):
                await invoke(
                    service,
                    token,
                    "read",
                    {"path": "/skills/" + name + "/SKILL.md"},
                    "test" + name,
                )
        assert "SKILL_V1" in await invoke(
            service, token, "read", {"path": "/skills/auto-test/SKILL.md"}, "auto"
        )
        with pytest.raises(PlatformToolError, match="EXECUTION_DENIED"):
            await invoke(service, token, "run_command", {}, "test")
        assert (
            await one.put(
                "/api/skills/" + skill["id"] + "/state",
                json={"enabled": False, "revision": skill["revision"]},
            )
        ).status_code == 200
        with pytest.raises(HTTPException) as err:
            await delegate(service, parent_token, "test2", aid, "work", "order2")
        assert err.value.status_code == 422
        assert (
            await delegate(
                service,
                parent_token,
                "test3",
                aid,
                "/manual-test /private-test",
                "order",
            )
        )["reused"]


async def test_unmounted_preview(app):
    from orchmesh.platform.tools import invoke as tool

    service = configure(app)
    one, _ = await admin(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        private = await create(two, "UNMOUNTED_BODY", "unmounted")
        parent = await run(two, None, "work")
        token = await start(service, parent)
        assert not (await definition(service, parent))["skills"]
        preview = await tool(
            service,
            token,
            "inspect_skill",
            {"scope": "mine", "id": private["id"]},
            "preview",
        )
        assert preview["preview_only"] and not preview["available_in_current_task"]
        viewed = preview["definition"]
        assert isinstance(viewed, dict) and viewed["content"] == "UNMOUNTED_BODY"
        with pytest.raises(PlatformToolError):
            await invoke(
                service,
                token,
                "read",
                {"path": "/skills/unmounted/SKILL.md"},
                "unauthorized",
            )
        assert (
            await one.get("/api/skill-authoring/drafts/" + private["id"])
        ).status_code == 200
        data = (
            b"---\nname: no-exec\ndescription: NOEXEC-DESC\n"
            b"allowed-tools: Bash\n---\nMANUAL"
        )
        skill = (
            await one.post("/api/skills/upload", files={"file": ("SKILL.md", data)})
        ).json()
        aid = (
            await one.post(
                "/api/agents",
                json={
                    "name": "QA",
                    "instructions": "work",
                    "tools": [],
                    "skills": [ref(skill)],
                },
            )
        ).json()["id"]
        test = await run(one, "draft:" + aid)
        live = await start(service, test)
        async with service.db.sessions() as session:
            prepared = await prepare(session, await session.get(Task, test), live)
            assert (
                "NOEXEC-DESC" in prepared.instructions
                and "MANUAL" not in prepared.instructions
            )
            assert not any(t["name"] == "run_command" for t in prepared.catalog)
        assert "MANUAL" in await invoke(
            service, live, "read", {"path": "/skills/no-exec/SKILL.md"}, "accessible"
        )
        with pytest.raises(PlatformToolError, match="EXECUTION_DENIED"):
            await invoke(service, live, "run_command", {}, "denied")
