import json
import uuid
from contextlib import aclosing
from importlib.resources import files

import pytest
from conftest import authenticated
from scenarios import staged_packages
from sqlalchemy import select, text
from test_default_skills import alembic
from test_model_settings import admin
from test_skills import bundle

from orchmesh.config import Settings
from orchmesh.platform.builtin_skills import RESOURCES, bundles, ensure_builtins
from orchmesh.platform.skills import (
    default_assistant_skills,
    freeze_skills,
    parse_bundle,
    unpack,
)
from orchmesh.storage import Base, Database, Skill, SkillInstallation, SkillRevision


async def test_current_agent_creator_round_trips_the_official_harness_parser(tmp_path):
    bundle = bundles()["agent-creator"]
    directory = tmp_path / "agent-creator"
    unpack(bundle["files"], directory)
    assert (
        await parse_bundle((directory / "SKILL.md").read_bytes())
        == bundle["definition"]
    )


@pytest.mark.parametrize(
    "resource",
    [
        "agent-creator-v1.json",
        "agent-creator-v2.json",
        "agent-creator-v3.json",
        "agent-creator-v4.json",
        "agent-creator-v6.json",
        "agent-creator-v7.json",
        "agent-creator-v8.json",
        "agent-creator-v9.json",
        "agent-creator-v10.json",
        "agent-creator-v11.json",
        "agent-creator-v12.json",
    ],
)
async def test_agent_creator_upgrade_keeps_previous_bindings_and_catalog_identity(
    app, tmp_path, resource
):
    old = json.loads(
        files("orchmesh").joinpath("resources/default-skills", resource).read_text()
    )
    current = bundles()["agent-creator"]
    assert old["revision"] != current["revision"]
    async with app.state.db.sessions.begin() as session:
        session.add(
            SkillRevision(
                id=old["revision"], files=old["files"], definition=old["definition"]
            )
        )
        session.add(
            Skill(
                id="retained-creator",
                name="agent-creator",
                description="v1",
                source="OrchMesh",
                revision=old["revision"],
                builtin=True,
                enabled=True,
            )
        )
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        skill = await session.get(Skill, "retained-creator")
        assert skill.revision == current["revision"]
        binding = {"id": skill.id, "revision": old["revision"]}
        assert (await freeze_skills(session, [binding]))[0]["revision"] == old[
            "revision"
        ]
        loaded = await staged_packages(session, [binding], tmp_path / "grants")
        assert loaded[0]["content"] == old["definition"]["content"]


async def test_builtins_are_protected_for_administrators_and_regular_users(app):
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
    client, _ = await admin(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        skills = (await client.get("/api/skills")).json()
        assert {s["name"] for s in skills} == set(RESOURCES)
        for skill in skills:
            assert skill["builtin"] and skill["enabled"] and skill["installed"]
            identifier, revision = skill["id"], skill["revision"]
            path = "/api/skills/" + identifier
            for user in (client, other):
                assert (await user.get(path)).status_code == 200
                assert (
                    await user.delete("/api/skill-installations/" + identifier)
                ).status_code == 409
            assert (
                await client.delete(path, params={"revision": revision})
            ).status_code == 409
            assert (
                await client.put(
                    path + "/state", json={"revision": revision, "enabled": False}
                )
            ).status_code == 409
            assert (
                await client.put(
                    path + "/file",
                    json={
                        "revision": revision,
                        "path": "SKILL.md",
                        "content": "replace",
                    },
                )
            ).status_code == 422
            imported = await client.post(
                "/api/skills/import",
                json={
                    "replace_id": identifier,
                    "revision": revision,
                    "source": "owner/repo",
                    "name": skill["name"],
                },
            )
            assert imported.status_code == 422 and "内置" in imported.json()["detail"]
            replacement = await client.post(
                "/api/skills/upload",
                params={"replace_id": identifier, "revision": revision},
                files={"file": ("replacement.zip", bundle(name=skill["name"]))},
            )
            assert (
                replacement.status_code == 422
                and "内置" in replacement.json()["detail"]
            )


async def test_startup_repairs_builtins_preserving_ids_and_old_revisions(app):
    original = bundles()["agent-creator"]
    async with app.state.db.sessions.begin() as session:
        session.add(
            SkillRevision(
                id="old-revision",
                files=original["files"],
                definition=original["definition"],
            )
        )
        session.add(
            Skill(
                id="retained-id",
                name="agent-creator",
                revision="old-revision",
                description="Old",
                source="upload",
                enabled=False,
            )
        )
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        await ensure_builtins(session)
        item = await session.get(Skill, "retained-id")
        assert item.builtin and item.enabled and item.revision == original["revision"]
        assert await freeze_skills(
            session, [{"id": item.id, "revision": "old-revision"}]
        )
        creator = await session.scalar(
            select(Skill).where(Skill.name == "skill-creator")
        )
        deleted_revision = creator.revision
        await session.delete(creator)
        for entry in await session.scalars(select(SkillInstallation)):
            await session.delete(entry)
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        assert {s.name for s in await session.scalars(select(Skill))} == set(RESOURCES)
        assert len(await default_assistant_skills(session, uuid.uuid4())) == 2
        assert await session.get(SkillRevision, deleted_revision)
        assert len(list(await session.scalars(select(SkillInstallation)))) == 4


async def test_new_deployment_migration_and_packaged_resources_work_without_download(
    tmp_path,
):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_dsn=f"sqlite+aiosqlite:///{tmp_path / 'clean.db'}",
    )
    db = Database(settings)
    try:
        # Reconstruct the pre-migration schema. create_all reflects current
        # models, so later columns must not masquerade as already migrated.
        async with db.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
            await connection.execute(text("ALTER TABLE skill DROP COLUMN builtin"))
        await alembic(settings, "stamp", "m20261104_agent_creator")
        await alembic(settings, "upgrade", "n20261104_builtin_skills")
        async with db.sessions.begin() as session:
            await ensure_builtins(session)
            skills = list(await session.scalars(select(Skill)))
            assert {item.name for item in skills} == set(RESOURCES)
            assert all(item.builtin and item.enabled for item in skills)
            for item in skills:
                revision = await session.get(SkillRevision, item.revision)
                assert "SKILL.md" in revision.files and revision.definition["content"]
    finally:
        await db.engine.dispose()
