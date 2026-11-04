import uuid

from sqlalchemy import select
from test_default_skills import alembic

from orchmesh.config import Settings
from orchmesh.storage import Base, Database, Skill, SkillInstallation, User


async def test_personal_skill_migration_seeds_creator_once_and_preserves_accounts(
    tmp_path,
):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        ORCHMESH_DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'migration.sqlite3'}",
    )
    db = Database(settings)
    owner = uuid.uuid4()
    try:
        async with db.engine.begin() as connection:
            await connection.run_sync(
                lambda c: Base.metadata.create_all(
                    c,
                    tables=[
                        t
                        for t in Base.metadata.sorted_tables
                        if t.name != "skill_installation"
                    ],
                )
            )
        async with db.sessions.begin() as session:
            session.add(
                User(
                    id=owner,
                    email="preserved@example.com",
                    hashed_password="fixture-only",
                )
            )
            for identifier, name in (
                ("creator", "skill-creator"),
                ("other", "other-proof"),
            ):
                session.add(
                    Skill(
                        id=identifier,
                        name=name,
                        description="Preserve",
                        source="upload",
                        revision="old-revision",
                        enabled=True,
                    )
                )
        await alembic(settings, "stamp", "j20261104_mcp")
        await alembic(settings, "upgrade", "k20261104_skill_installs")
        async with db.sessions.begin() as session:
            entries = list(await session.scalars(select(SkillInstallation)))
            assert [(e.owner_id, e.skill_id) for e in entries] == [(owner, "creator")]
            await session.delete(entries[0])
        await alembic(settings, "upgrade", "k20261104_skill_installs")
        async with db.sessions() as session:
            assert not list(await session.scalars(select(SkillInstallation)))
            assert await session.get(User, owner)
            assert len(list(await session.scalars(select(Skill)))) == 2
    finally:
        await db.engine.dispose()
