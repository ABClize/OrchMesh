from contextlib import aclosing
from unittest.mock import Mock

from conftest import PASSWORD, authenticated
from sqlalchemy import select
from test_model_settings import admin
from test_models import profiles
from test_skills import bundle

from orchmesh.accounts import UserCreate, create_account
from orchmesh.platform.catalog import freeze_definition
from orchmesh.storage import (
    AgentDefinition,
    AgentVersion,
    Skill,
    SkillInstallation,
    SkillRevision,
    Task,
)


async def public_skill(client, name="installed-proof"):
    response = await client.post(
        "/api/skills/upload", files={"file": ("proof.zip", bundle(name=name))}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_personal_installation_isolation_and_slash_authorization(
    app,
):
    one, _ = await admin(app)
    two = await authenticated(app, "two@example.com")
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(one), aclosing(two):
        skill = await public_skill(one)
        path = f"/api/skill-installations/{skill['id']}"
        assert (await two.get("/api/skill-installations")).json() == []
        assert (await two.get("/api/capabilities")).json()["skills"] == []
        for _ in range(2):
            assert (await one.put(path)).status_code == 200
        assert len((await one.get("/api/skill-installations")).json()) == 1
        assert (await two.get("/api/skill-installations")).json() == []
        assert (await one.get("/api/skills")).json()[0]["installed"] is True
        assert (await two.get("/api/skills")).json()[0]["installed"] is False
        cid = (await two.post("/api/conversations")).json()["id"]
        for request in (
            {"text": "/installed-proof use it", "request_id": "typed"},
            {
                "text": "/installed-proof use it",
                "request_id": "forged",
                "skills": [{"id": skill["id"], "revision": skill["revision"]}],
            },
        ):
            response = await two.post(f"/api/conversations/{cid}/runs", json=request)
            assert response.status_code == 422
            assert "添加到我的技能" in response.json()["detail"]
        assert (await two.put(path)).status_code == 200
        assert (await two.get("/api/capabilities")).json()["skills"][0][
            "name"
        ] == skill["name"]
        await one.delete(path)
        assert len((await two.get("/api/skill-installations")).json()) == 1
        assert len((await one.get("/api/skills")).json()) == 1
        assert (await one.put(path)).status_code == 200


async def test_removal_preserves_agent_bindings_public_bundles_and_admitted_tasks(app):
    client, _ = await admin(app)
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(client):
        skill = await public_skill(client)
        path = f"/api/skill-installations/{skill['id']}"
        await client.put(path)
        agent = (
            await client.post(
                "/api/agents",
                json={
                    "name": "Retained agent",
                    "instructions": "Follow the skill",
                    "skills": [{"id": skill["id"], "revision": skill["revision"]}],
                },
            )
        ).json()
        async with app.state.db.sessions.begin() as session:
            record = await session.get(AgentDefinition, agent["id"])
            frozen = await freeze_definition(session, record)
            version = AgentVersion(
                id="retained-version", agent_id=record.id, definition=frozen
            )
            session.add(version)
            record.published_version = version.id
        cid = (
            await client.post("/api/conversations", json={"agent_id": agent["id"]})
        ).json()["id"]
        task = await client.post(
            f"/api/conversations/{cid}/runs",
            json={"text": "/installed-proof use it", "request_id": "before-removal"},
        )
        assert task.status_code == 202, task.text
        listing = (await client.get("/api/skill-installations")).json()
        assert listing[0]["used_by"] == [{"id": agent["id"], "name": "Retained agent"}]
        assert (await client.delete(path)).status_code == 200
        assert (await client.delete(path)).status_code == 200
        assert (await client.get("/api/skill-installations")).json() == []
        assert (await client.get("/api/capabilities")).json()["skills"] == []
        fixed = (await client.get(f"/api/capabilities?conversation_id={cid}")).json()[
            "skills"
        ]
        assert fixed[0]["revision"] == skill["revision"]
        assert fixed[0]["category"] == "当前智能体"
        async with app.state.db.sessions() as session:
            saved = await session.get(Task, task.json()["id"])
            assert saved.definition["skills"][0]["revision"] == skill["revision"]
            assert await session.get(SkillRevision, skill["revision"])
            assert await session.get(Skill, skill["id"])


async def test_disabled_detail_and_deleted_installation_removal(
    app,
):
    one, _ = await admin(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        skill = await public_skill(one)
        path = f"/api/skill-installations/{skill['id']}"
        await one.put(path)
        await one.put(
            f"/api/skills/{skill['id']}/state",
            json={"enabled": False, "revision": skill["revision"]},
        )
        assert (await two.get(f"/api/skills/{skill['id']}")).status_code == 200
        assert (await two.put(path)).status_code == 409
        assert (await one.get("/api/capabilities")).json()["skills"] == []
        assert (await one.get("/api/skill-installations")).json()[0]["enabled"] is False
        removed = await one.delete(
            f"/api/skills/{skill['id']}?revision={skill['revision']}"
        )
        assert removed.status_code == 200, removed.text
        entry = (await one.get("/api/skill-installations")).json()[0]
        assert entry["deleted"] and entry["name"] == skill["name"]
        assert entry["revision"] is None
        assert (await one.put(path)).status_code == 404
        assert (await one.delete(path)).status_code == 200


async def test_new_accounts_get_creator_once_and_removal_also_stops_default_loading(
    app,
):
    from orchmesh.platform.skills import default_assistant_skills

    client, _ = await admin(app)
    async with aclosing(client):
        creator = await public_skill(client, "skill-creator")
        async with app.state.db.sessions() as session:
            user = await create_account(
                session, UserCreate(email="new@example.com", password=PASSWORD)
            )
            owner = user.id
            assert len(await default_assistant_skills(session, owner)) == 1
        new = await authenticated(app, "new@example.com")
        async with aclosing(new):
            await new.delete(f"/api/skill-installations/{creator['id']}")
            async with app.state.db.sessions() as session:
                assert await default_assistant_skills(session, owner) == []
                assert await session.get(Skill, creator["id"])
                assert not list(
                    await session.scalars(
                        select(SkillInstallation).where(
                            SkillInstallation.owner_id == owner
                        )
                    )
                )
