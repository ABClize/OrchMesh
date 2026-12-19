import asyncio
import json
import os
import subprocess
from importlib.resources import files

import pytest
from scenarios import staged_packages
from sqlalchemy import select

from orchmesh.config import ROOT, Settings
from orchmesh.platform.skills import freeze_skills, parse_bundle, unpack
from orchmesh.storage import Base, Database, Skill, SkillRevision


async def alembic(settings, *arguments):
    result = await asyncio.to_thread(
        subprocess.run,
        [str(ROOT / "apps/server/.venv/bin/python"), "-m", "alembic", *arguments],
        cwd=ROOT / "apps/server",
        env={
            **os.environ,
            "ORCHMESH_DATABASE_URL": settings.database_url,
            "ORCHMESH_DATA_DIR": str(settings.data_dir),
        },
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
async def catalog(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_dsn="sqlite+aiosqlite:///" + str(tmp_path / "catalog.sqlite3"),
    )
    db = Database(settings)
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await alembic(settings, "stamp", "g20261102_sessions")
    yield settings, db
    await db.engine.dispose()


async def test_default_skill_seed_is_once_only_and_preserves_edits_disable_and_deletion(
    catalog, tmp_path
):
    settings, db = catalog
    await alembic(settings, "upgrade", "h20261104_skill_creator")
    async with db.sessions.begin() as session:
        item = await session.scalar(select(Skill).where(Skill.name == "skill-creator"))
        assert item and item.enabled and item.source == "anthropics/skills"
        identifier, revision = item.id, item.revision
        bindings = await freeze_skills(
            session, [{"id": item.id, "revision": item.revision}]
        )
        loaded = await staged_packages(session, bindings, tmp_path / "task")
        assert loaded[0]["name"] == "skill-creator"
        assert (
            tmp_path / "task/skills/skill-creator/scripts/package_skill.py"
        ).is_file()
        item.description, item.enabled = "User description", False
    await alembic(settings, "upgrade", "h20261104_skill_creator")
    async with db.sessions.begin() as session:
        item = await session.get(Skill, identifier)
        assert item.description == "User description" and not item.enabled
        assert item.revision == revision
        await session.delete(item)
    await alembic(settings, "upgrade", "h20261104_skill_creator")
    async with db.sessions() as session:
        assert (
            await session.scalar(select(Skill).where(Skill.name == "skill-creator"))
            is None
        )
        assert await session.get(SkillRevision, revision) is not None


async def test_existing_same_name_skill_is_preserved_by_default_seed(catalog):
    settings, db = catalog
    async with db.sessions.begin() as session:
        session.add(
            Skill(
                id="existing",
                name="skill-creator",
                description="Custom instructions",
                source="upload",
                revision="custom",
                enabled=False,
            )
        )
    await alembic(settings, "upgrade", "h20261104_skill_creator")
    async with db.sessions() as session:
        items = list(await session.scalars(select(Skill)))
        assert len(items) == 1 and items[0].id == "existing"
        assert items[0].revision == "custom" and not items[0].enabled
        assert items[0].description == "Custom instructions"
        assert await session.scalar(select(SkillRevision)) is None


async def test_vendored_bundle_uses_the_official_harness_parser_and_preserves_resources(
    tmp_path,
):
    bundle = json.loads(
        files("orchmesh")
        .joinpath("resources/default-skills/skill-creator-ca45fc49.json")
        .read_text()
    )
    directory = tmp_path / "skill-creator"
    unpack(bundle["files"], directory)
    parsed = await parse_bundle((directory / "SKILL.md").read_bytes())
    assert parsed == bundle["definition"]
    assert parsed["warnings"] == []
    assert "Apache License" in (directory / "LICENSE.txt").read_text()
    assert len([path for path in directory.rglob("*") if path.is_file()]) == len(
        bundle["files"]
    )


async def test_agent_creator_mcp_bundle_matches_the_official_parser(tmp_path):
    from orchmesh.platform.builtin_skills import bundles

    bundle = bundles()["agent-creator"]
    unpack(bundle["files"], tmp_path / "agent-creator")
    parsed = await parse_bundle((tmp_path / "agent-creator" / "SKILL.md").read_bytes())
    assert parsed == bundle["definition"]
