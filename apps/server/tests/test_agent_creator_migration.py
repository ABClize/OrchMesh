import json
import uuid
from importlib.resources import files

from sqlalchemy import select
from test_default_skills import alembic

from orchmesh.config import Settings
from orchmesh.platform.skills import freeze_skills, parse_bundle, unpack
from orchmesh.storage import (
    Base,
    Database,
    Skill,
    SkillInstallation,
    SkillRevision,
    User,
)


async def test_agent_creator_migration_installs_once_and_preserves_history(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_dsn=f"sqlite+aiosqlite:///{tmp_path / 'migration.db'}",
    )
    db = Database(settings)
    owner = uuid.uuid4()
    try:
        async with db.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with db.sessions.begin() as session:
            session.add(
                User(id=owner, email="existing@example.com", hashed_password="fixture")
            )
        await alembic(settings, "stamp", "l20261104_skill_draft_delete")
        await alembic(settings, "upgrade", "m20261104_agent_creator")
        async with db.sessions.begin() as session:
            skill = await session.scalar(
                select(Skill).where(Skill.name == "agent-creator")
            )
            assert skill and skill.source == "OrchMesh"
            identifier, revision = skill.id, skill.revision
            bindings = await freeze_skills(
                session, [{"id": skill.id, "revision": skill.revision}]
            )
            assert bindings[0]["name"] == "agent-creator"
            bundle = await session.get(SkillRevision, revision)
            unpack(bundle.files, tmp_path / "agent-creator")
            assert (
                await parse_bundle((tmp_path / "agent-creator/SKILL.md").read_bytes())
                == bundle.definition
            )
            await session.delete(
                await session.get(SkillInstallation, (owner, identifier))
            )
            skill.description, skill.enabled = "User edit", False
        await alembic(settings, "upgrade", "m20261104_agent_creator")
        async with db.sessions.begin() as session:
            skill = await session.get(Skill, identifier)
            assert skill.description == "User edit" and not skill.enabled
            assert not await session.get(SkillInstallation, (owner, identifier))
            await session.delete(skill)
        await alembic(settings, "upgrade", "m20261104_agent_creator")
        async with db.sessions() as session:
            assert not await session.get(Skill, identifier)
            assert await session.get(SkillRevision, revision)
            assert await session.get(User, owner)
    finally:
        await db.engine.dispose()


async def test_agent_creator_seed_preserves_existing_disabled_skill(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_dsn=f"sqlite+aiosqlite:///{tmp_path / 'existing.db'}",
    )
    db = Database(settings)
    try:
        async with db.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with db.sessions.begin() as session:
            session.add(
                Skill(
                    id="custom",
                    name="agent-creator",
                    description="Keep",
                    source="upload",
                    revision="user-version",
                    enabled=False,
                )
            )
        await alembic(settings, "stamp", "l20261104_skill_draft_delete")
        await alembic(settings, "upgrade", "m20261104_agent_creator")
        async with db.sessions() as session:
            skill = await session.get(Skill, "custom")
            assert skill.revision == "user-version" and not skill.enabled
            assert skill.description == "Keep"
            bundle = json.loads(
                files("orchmesh")
                .joinpath("resources/default-skills/agent-creator-v1.json")
                .read_text()
            )
            assert not await session.get(SkillRevision, bundle["revision"])
    finally:
        await db.engine.dispose()
