import json
from contextlib import aclosing
from importlib.resources import files

import pytest
from conftest import authenticated
from scenarios import admit, complete, configure, staged_packages, start
from sqlalchemy import select
from toolkit import invoke

from orchmesh.platform.turn import prepare
from orchmesh.storage import Skill, SkillInstallation, SkillRevision, Task, User


@pytest.fixture
async def default_skill(app):
    bundle = json.loads(
        files("orchmesh")
        .joinpath("resources/default-skills/skill-creator-ca45fc49.json")
        .read_text()
    )
    async with app.state.db.sessions.begin() as session:
        session.add(
            SkillRevision(
                id=bundle["revision"],
                definition=bundle["definition"],
                files=bundle["files"],
            )
        )
        session.add(
            Skill(
                id="creator-default",
                name="skill-creator",
                description=bundle["definition"]["description"],
                source=bundle["source"],
                revision=bundle["revision"],
                enabled=True,
                builtin=True,
            )
        )
        for user in await session.scalars(select(User)):
            session.add(
                SkillInstallation(
                    owner_id=user.id, skill_id="creator-default", name="skill-creator"
                )
            )
    return bundle


async def test_builtin_orchmesh_freezes_default_skill_for_all_users(
    app, monkeypatch, default_skill
):
    manager = configure(app)
    for email in ("one@example.com", "two@example.com"):
        client = await authenticated(app, email)
        async with aclosing(client):
            import uuid

            owner = uuid.UUID((await client.get("/api/me")).json()["id"])
            cid = (await client.post("/api/conversations")).json()["id"]
            task_id = await manager.admit(owner, cid, "Create a skill", "first")
            async with app.state.db.sessions() as session:
                task = await session.get(Task, task_id)
                assert task.definition["name"] == "OrchMesh"
                assert task.definition["skills"] == [
                    {
                        "id": "creator-default",
                        "revision": default_skill["revision"],
                        "name": "skill-creator",
                        "description": default_skill["definition"]["description"],
                    }
                ]


async def test_bound_task_keeps_original_skill_after_library_update_and_deletion(
    app, monkeypatch, default_skill, tmp_path
):
    import uuid

    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        first = await manager.admit(owner, cid, "First", "first")
        await complete(manager, first)
        async with app.state.db.sessions.begin() as session:
            session.add(
                SkillRevision(
                    id="next-revision",
                    files=default_skill["files"],
                    definition={
                        **default_skill["definition"],
                        "description": "Updated",
                    },
                )
            )
            (await session.get(Skill, "creator-default")).revision = "next-revision"
        second = await manager.admit(owner, cid, "Second", "second")
        async with app.state.db.sessions.begin() as session:
            old = await session.get(Task, first)
            assert old.definition["skills"][0]["revision"] == default_skill["revision"]
            assert (await session.get(Task, second)).definition["skills"][0][
                "revision"
            ] == "next-revision"
            await session.delete(await session.get(Skill, "creator-default"))
        async with app.state.db.sessions() as session:
            loaded = await staged_packages(
                session,
                (await session.get(Task, first)).definition["skills"],
                tmp_path / "grants",
            )
            assert loaded[0]["content"] == default_skill["definition"]["content"]


@pytest.mark.parametrize("available", [False, None])
async def test_disabled_or_deleted_default_does_not_block_chat(
    app, monkeypatch, default_skill, available
):
    import uuid

    manager = configure(app)
    async with app.state.db.sessions.begin() as session:
        item = await session.get(Skill, "creator-default")
        if available is None:
            await session.delete(item)
        else:
            item.enabled = False
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        task_id = await manager.admit(owner, cid, "Hello", "hello")
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, task_id)).definition["skills"] == []


async def test_only_explicit_agents_keep_their_own_skill_configuration(
    app, monkeypatch, default_skill
):
    import uuid

    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        agent = (
            await client.post(
                "/api/agents",
                json={"name": "Custom", "instructions": "Custom", "skills": []},
            )
        ).json()
        for body in (
            {"agent_id": agent["id"], "trial_revision": agent["revision"]},
            {},
        ):
            cid = (await client.post("/api/conversations", json=body)).json()["id"]
            task_id = await manager.admit(owner, cid, "Own config", "first:" + cid)
            async with app.state.db.sessions() as session:
                skills = (await session.get(Task, task_id)).definition.get("skills")
                assert bool(skills) == (not body)


async def test_builtin_runtime_notes_are_only_sent_when_reading_the_bound_skill(
    app, default_skill
):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        async with manager.db.sessions.begin() as session:
            turn = await prepare(session, await session.get(Task, tid), token)
        path = "/skills/skill-creator/SKILL.md"
        assert path not in turn.instructions
        assert "skill-creator" not in turn.instructions
        assert turn.creators == {"skill-creator": default_skill["revision"]}
        assert not turn.preload
        assert "scripts.package_skill" not in turn.instructions
        assert "skill_guidance" not in turn.instructions
        excerpt = await invoke(
            manager, token, "read", {"path": path, "limit": 2}, "read-skill"
        )
        assert "scripts.package_skill" in excerpt
        assert "1\t---" in excerpt
        page = await invoke(
            manager, token, "read", {"path": path, "offset": 2, "limit": 1}, "more"
        )
        assert "scripts.package_skill" not in page
        assert page.startswith("2\t")
        assert not (manager.settings.data_dir / "boxlite").exists()


async def test_custom_agent_reads_builtin_skill_without_author_notes(
    app, default_skill
):
    import uuid

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        response = await client.post(
            "/api/agents",
            json={
                "name": "Reader",
                "instructions": "Read the bound skill.",
                "tools": [],
                "skills": [
                    {"id": "creator-default", "revision": default_skill["revision"]}
                ],
            },
        )
        agent = response.raise_for_status().json()
        conversation = await client.post(
            "/api/conversations",
            json={"agent_id": agent["id"], "trial_revision": agent["revision"]},
        )
        cid = conversation.raise_for_status().json()["id"]
        tid = await manager.admit(owner, cid, "Read", "read-builtin")
        token = await start(manager, tid)
        excerpt = await invoke(
            manager,
            token,
            "read",
            {"path": "/skills/skill-creator/SKILL.md", "limit": 1},
        )
        assert excerpt == "1\t---"
        assert not (manager.settings.data_dir / "boxlite").exists()
