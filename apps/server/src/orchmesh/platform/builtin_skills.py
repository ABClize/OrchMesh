"""Versioned application resources, available without network access or setup."""

import hashlib
import json
from datetime import UTC, datetime
from functools import lru_cache
from importlib.resources import files

from sqlalchemy import literal, select, true

from ..storage import Skill, SkillInstallation, SkillRevision, User

RESOURCES = {
    "skill-creator": "skill-creator-ca45fc49.json",
    "agent-creator": "agent-creator-v5.json",
}
PROTECTED = "系统内置技能随应用提供，不能修改、停用、删除或移除。"


@lru_cache
def bundles():
    result = {}
    for name, path in RESOURCES.items():
        bundle = json.loads(
            files("orchmesh")
            .joinpath("resources/default-skills", path)
            .read_text(encoding="utf-8")
        )
        digest = hashlib.sha256(
            json.dumps(bundle["files"], sort_keys=True).encode()
        ).hexdigest()
        if digest != bundle["revision"] or bundle["definition"]["name"] != name:
            raise RuntimeError(f"Invalid built-in Skill bundle: {name}")
        result[name] = bundle
    return result


async def ensure_builtins(session):
    """Repair missing entries; preserve catalog IDs and all frozen revisions."""
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    from .skills import publish_revision

    insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
    for name, bundle in bundles().items():
        existing = await session.scalar(select(Skill).where(Skill.name == name))
        if existing and await session.get(SkillRevision, existing.revision):
            await publish_revision(session, existing.id, existing.revision)
        await session.execute(
            insert(SkillRevision)
            .values(
                id=bundle["revision"],
                files=bundle["files"],
                definition=bundle["definition"],
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        values = dict(
            name=name,
            description=bundle["definition"]["description"],
            source=bundle["source"],
            revision=bundle["revision"],
            builtin=True,
            enabled=True,
            author_id=None,
        )
        await session.execute(
            insert(Skill)
            .values(id="builtin:" + name, **values)
            .on_conflict_do_update(index_elements=["name"], set_=values)
        )
        item = await session.scalar(
            select(Skill)
            .where(Skill.name == name)
            .execution_options(populate_existing=True)
        )
        await publish_revision(session, item.id, bundle["revision"])
        await session.execute(
            insert(SkillInstallation)
            .from_select(
                ["owner_id", "skill_id", "name", "created_at"],
                select(
                    User.id,
                    literal(item.id),
                    literal(name),
                    literal(datetime.now(UTC).isoformat()),
                ).where(true()),
            )
            .on_conflict_do_nothing(index_elements=["owner_id", "skill_id"])
        )
