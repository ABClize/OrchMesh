"""Owner-scoped personal skill entries; removal never edits public resources."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    AgentVersion,
    Skill,
    SkillInstallation,
    SkillRevision,
    User,
)
from .skills import BUILTIN_PROTECTED, SKILL_TITLE


async def install_defaults(session: AsyncSession, user: User) -> None:
    skills = await session.scalars(
        select(Skill).where(Skill.builtin.is_(True), Skill.enabled.is_(True))
    )
    for skill in skills:
        session.add(
            SkillInstallation(owner_id=user.id, skill_id=skill.id, name=skill.name)
        )


async def personal_bindings(session: AsyncSession, owner) -> dict[str, list[dict]]:
    agents = list(
        await session.scalars(
            select(AgentDefinition)
            .where(
                AgentDefinition.owner_id == owner,
                AgentDefinition.archived.is_(False),
            )
            .order_by(AgentDefinition.name)
        )
    )
    versions = {
        v.id: v.definition
        for v in await session.scalars(
            select(AgentVersion).where(
                AgentVersion.agent_id.in_([a.id for a in agents]),
                AgentVersion.id.in_(
                    [a.published_version for a in agents if a.published_version]
                ),
            )
        )
    }
    result: dict[str, list[dict]] = {}
    for agent in agents:
        bindings = [
            *agent.draft.get("skills", []),
            *versions.get(agent.published_version or "", {}).get("skills", []),
        ]
        for identifier in {b["id"] for b in bindings if b.get("kind") != "draft"}:
            result.setdefault(identifier, []).append(
                {"id": agent.id, "name": agent.name}
            )
    return result


def router(auth, db):
    api = APIRouter(prefix="/api/skill-installations", tags=["skill-installations"])

    @api.get("")
    async def listing(user: Annotated[User, Depends(auth.current_user)]) -> list[dict]:
        async with db.sessions() as session:
            entries = list(
                await session.scalars(
                    select(SkillInstallation)
                    .where(SkillInstallation.owner_id == user.id)
                    .order_by(SkillInstallation.created_at, SkillInstallation.skill_id)
                )
            )
            catalog = {
                row.id: row
                for row in await session.execute(
                    select(
                        Skill.id,
                        Skill.name,
                        Skill.revision,
                        Skill.description,
                        Skill.enabled,
                        Skill.builtin,
                        SKILL_TITLE,
                    )
                    .join(SkillRevision, Skill.revision == SkillRevision.id)
                    .where(Skill.id.in_([e.skill_id for e in entries]))
                )
            }
            bindings = await personal_bindings(session, user.id)
            return [
                {
                    "id": entry.skill_id,
                    **(
                        {"title": catalog[entry.skill_id].title}
                        if entry.skill_id in catalog and catalog[entry.skill_id].title
                        else {}
                    ),
                    "name": catalog[entry.skill_id].name
                    if entry.skill_id in catalog
                    else entry.name,
                    "description": catalog[entry.skill_id].description
                    if entry.skill_id in catalog
                    else "此技能已从公共技能库移除。",
                    "revision": catalog[entry.skill_id].revision
                    if entry.skill_id in catalog
                    else None,
                    "enabled": bool(
                        catalog.get(entry.skill_id) and catalog[entry.skill_id].enabled
                    ),
                    "deleted": entry.skill_id not in catalog,
                    "builtin": bool(
                        catalog.get(entry.skill_id) and catalog[entry.skill_id].builtin
                    ),
                    "installed_at": entry.created_at,
                    "used_by": bindings.get(entry.skill_id, []),
                }
                for entry in entries
            ]

    @api.put("/{identifier}")
    async def install(
        identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            skill = await session.get(Skill, identifier, with_for_update={"read": True})
            if not skill:
                raise HTTPException(404, "技能不存在或已删除。")
            if not skill.enabled:
                raise HTTPException(409, "技能已停用，暂时无法添加。")
            if not await session.get(SkillInstallation, (user.id, identifier)):
                try:
                    async with session.begin_nested():
                        session.add(
                            SkillInstallation(
                                owner_id=user.id, skill_id=identifier, name=skill.name
                            )
                        )
                        await session.flush()
                except IntegrityError:
                    # A concurrent click installed the same public entry.
                    if not await session.get(SkillInstallation, (user.id, identifier)):
                        raise
            return {"id": identifier, "status": "installed"}

    @api.delete("/{identifier}")
    async def remove(
        identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            skill = await session.get(Skill, identifier)
            if skill and skill.builtin:
                raise HTTPException(409, BUILTIN_PROTECTED)
            entry = await session.get(
                SkillInstallation, (user.id, identifier), with_for_update=True
            )
            if entry:
                await session.delete(entry)
        return {"id": identifier, "status": "removed"}

    return api
