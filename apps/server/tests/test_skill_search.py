from contextlib import aclosing

import pytest
from conftest import authenticated
from test_model_settings import admin
from test_session_lifecycle import configure

from orchmesh.platform.tools import invoke
from orchmesh.storage import Task


async def public_skill(client, name, description):
    response = await client.post(
        "/api/skills/upload",
        files={
            "file": (
                "SKILL.md",
                f"---\nname: {name}\ndescription: {description}\n---\nSkill body.",
            )
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_find_skill_searches_the_public_market_with_pagination(app, monkeypatch):
    manager = configure(app, monkeypatch)
    client, owner = await admin(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        planner = await public_skill(client, "map-planner", "地图 路线规划")
        weather = await public_skill(client, "map-weather", "地图 天气查询")
        await public_skill(client, "report-writer", "报告 汇总")
        disabled = await public_skill(client, "map-disabled", "地图 停用项")
        await client.put(f"/api/skill-installations/{planner['id']}")
        await client.put(
            f"/api/skills/{disabled['id']}/state",
            json={"enabled": False, "revision": disabled["revision"]},
        )
        for user in (client, other):
            draft = await user.post(
                "/api/skill-authoring/drafts",
                json={
                    "content": (
                        "---\nname: private-map\ndescription: 地图 私有\n---\nPrivate."
                    ),
                    "request_id": "private-map",
                },
            )
            assert draft.status_code == 200, draft.text
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Search skills", "market-search")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)

        first = await invoke(
            manager, task, "find_skill", {"query": "地图", "limit": 1}, "first"
        )
        assert first["source"] == "skill_marketplace" and first["total"] == 2
        assert first["has_more"] and first["offset"] == 0 and first["limit"] == 1
        assert first["skills"][0]["id"] == planner["id"]
        assert first["skills"][0]["installed"]
        second = await invoke(
            manager,
            task,
            "find_skill",
            {"query": "地图", "limit": 1, "offset": 1},
            "second",
        )
        assert not second["has_more"]
        assert second["skills"][0]["id"] == weather["id"]
        assert not second["skills"][0]["installed"]

        for index, query in enumerate(("MAP 规划", "map-planner")):
            matched = await invoke(
                manager, task, "find_skill", {"query": query}, f"matched-{index}"
            )
            assert [item["id"] for item in matched["skills"]] == [planner["id"]]
        for index, query in enumerate(("%", "_", "missing-skill")):
            missing = await invoke(
                manager, task, "find_skill", {"query": query}, f"missing-{index}"
            )
            assert missing["total"] == 0 and missing["skills"] == []
        all_skills = await invoke(manager, task, "find_skill", {}, "browse")
        assert all_skills["total"] == 3
        assert {item["name"] for item in all_skills["skills"]} == {
            "map-planner",
            "map-weather",
            "report-writer",
        }
        assert "current_task_skills" not in all_skills
        assert all("definition" not in item for item in all_skills["skills"])
        preview = await invoke(
            manager,
            task,
            "inspect_skill",
            {"id": planner["id"], "scope": "catalog"},
            "preview",
        )
        assert preview["preview_only"] and not preview["available_in_current_task"]
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, tid)).definition["skills"] == []
        for args in (
            {"limit": 0},
            {"limit": 51},
            {"offset": -1},
            {"query": "x" * 201},
            {"scope": "mine"},
        ):
            with pytest.raises(ValueError):
                await invoke(manager, task, "find_skill", args, "invalid")
