"""Explicit user gestures select authorized immutable task capabilities."""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_, select

from ..storage import (
    AgentDefinition,
    AgentVersion,
    Conversation,
    Skill,
    SkillDraft,
    SkillInstallation,
    SkillRevision,
    User,
)
from .skills import freeze_skills

SKILLS = re.compile(r"(?:^|\s)/([a-z0-9]+(?:-[a-z0-9]+)*)(?=\s|$)")


class ExplicitSkill(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    revision: str = Field(min_length=1, max_length=64)
    kind: Literal["published", "draft"] = "published"


def request_identity(skills):
    return {
        "skills": sorted(skills, key=lambda x: (x["kind"], x["id"], x["revision"])),
    }


def user_invocable(revision):
    return revision and revision.definition.get("invocation", {}).get(
        "userInvocable", True
    )


async def explicit_skill(session, owner, binding):
    if binding["kind"] == "draft":
        item = await session.get(
            SkillDraft, binding["id"], with_for_update=True, populate_existing=True
        )
        if not item or item.deleted_at or item.owner_id != owner:
            raise HTTPException(404, "私有技能不存在")
        if item.revision != binding["revision"]:
            raise HTTPException(409, "私有技能已更新，请重新选择")
        revision = await session.get(SkillRevision, item.revision)
        frozen = {
            "id": item.id,
            "revision": item.revision,
            "name": revision.definition["name"],
            "description": revision.definition["description"],
            "kind": "draft",
        }
    else:
        installation = await session.get(
            SkillInstallation, (owner, binding["id"]), with_for_update={"read": True}
        )
        public = await session.get(Skill, binding["id"])
        if not installation and not (public and public.builtin):
            raise HTTPException(422, "请先将此技能添加到我的技能。")
        try:
            frozen = (await freeze_skills(session, [binding]))[0]
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        revision = await session.get(SkillRevision, frozen["revision"])
    if not user_invocable(revision):
        raise HTTPException(422, "此技能不允许用户显式调用")
    return frozen


async def select_capabilities(
    session, owner, prompt, definition, skills, *, pinned=False
):
    skill_names = set(SKILLS.findall(prompt))
    bound = {item["name"]: item for item in definition.get("skills", [])}
    selected = {}
    for binding in skills:
        existing = next(
            (
                item
                for item in bound.values()
                if item["id"] == binding["id"]
                and item["revision"] == binding["revision"]
            ),
            None,
        )
        if pinned and existing:
            revision = await session.get(SkillRevision, existing["revision"])
            if not user_invocable(revision):
                raise HTTPException(422, "此技能不允许用户显式调用")
            frozen = existing
        else:
            frozen = await explicit_skill(session, owner, binding)
        if frozen["name"] not in skill_names:
            raise HTTPException(422, "所选技能需要在消息中保留 /技能名")
        previous = selected.get(frozen["name"])
        if previous and previous["revision"] != frozen["revision"]:
            raise HTTPException(409, "同一轮不能选择同名技能的不同版本")
        if (
            pinned
            and frozen["name"] in bound
            and bound[frozen["name"]]["revision"] != frozen["revision"]
        ):
            raise HTTPException(409, "不能替换智能体或试用对话已绑定的技能版本")
        selected[frozen["name"]] = frozen
    # Hand-typed slash gestures work too. Explicit picker references
    # win ambiguous names, while immutable agent bindings keep their version.
    for name in sorted(skill_names - selected.keys() - bound.keys()):
        public = await session.scalar(
            select(Skill)
            .outerjoin(
                SkillInstallation,
                and_(
                    SkillInstallation.skill_id == Skill.id,
                    SkillInstallation.owner_id == owner,
                ),
            )
            .where(
                Skill.name == name,
                Skill.enabled.is_(True),
                or_(Skill.builtin.is_(True), SkillInstallation.owner_id == owner),
            )
        )
        if public:
            revision = await session.get(SkillRevision, public.revision)
            if user_invocable(revision):
                selected[name] = await explicit_skill(
                    session,
                    owner,
                    {"kind": "published", "id": public.id, "revision": public.revision},
                )
            continue
        drafts = list(
            await session.scalars(
                select(SkillDraft).where(
                    SkillDraft.owner_id == owner, SkillDraft.deleted_at.is_(None)
                )
            )
        )
        matches = []
        for draft in drafts:
            revision = await session.get(SkillRevision, draft.revision)
            if revision.definition["name"] == name and user_invocable(revision):
                matches.append(draft)
        if len(matches) > 1:
            raise HTTPException(409, "存在同名私有草稿，请从 / 菜单选择具体版本")
        if matches:
            draft = matches[0]
            selected[name] = await explicit_skill(
                session,
                owner,
                {"kind": "draft", "id": draft.id, "revision": draft.revision},
            )
        else:
            public = await session.scalar(select(Skill).where(Skill.name == name))
            if public:
                message = (
                    "此技能已停用，暂时无法使用。"
                    if not public.enabled
                    else "请先将此技能添加到我的技能。"
                )
                raise HTTPException(422, message)
    for name in (skill_names & bound.keys()) - selected.keys():
        revision = await session.get(SkillRevision, bound[name]["revision"])
        if not user_invocable(revision):
            raise HTTPException(422, "此技能不允许用户显式调用")
    bound.update(selected)
    definition["skills"] = list(bound.values())
    if skills:
        definition["input_capabilities"] = request_identity(skills)


async def authorize_invocation(session, definition, user_text: str | None):
    """Manual-only skills cannot be triggered by a child or mounted by accident."""
    from sqlalchemy.orm import load_only

    manual = set(SKILLS.findall(user_text or ""))
    bindings = definition.get("skills", [])
    if not bindings:
        return
    revisions = {
        r.id: r
        for r in await session.scalars(
            select(SkillRevision)
            .options(load_only(SkillRevision.definition))
            .where(SkillRevision.id.in_([b["revision"] for b in bindings]))
        )
    }
    allowed = []
    for binding in bindings:
        rev = revisions.get(binding["revision"])
        if not rev or rev.definition["name"] != binding["name"]:
            raise HTTPException(422, "技能版本不可用")
        invocation = rev.definition.get("invocation", {})
        if (
            invocation.get("modelInvocable", True)
            or user_invocable(rev)
            and binding["name"] in manual
            or (user_text is not None and definition.get("skill_trial"))
        ):
            allowed.append(binding)
    definition["skills"] = allowed


def router(auth, db):
    api = APIRouter(prefix="/api/capabilities", tags=["capabilities"])

    @api.get("")
    async def options(
        user: Annotated[User, Depends(auth.current_user)],
        conversation_id: str | None = None,
    ) -> dict:
        async with db.sessions() as session:
            bound = []
            trial = False
            if conversation_id:
                conversation = await session.get(Conversation, conversation_id)
                if not conversation or conversation.user_id != user.id:
                    raise HTTPException(404, "对话不存在")
                if conversation.skill_trial:
                    trial = True
                    binding = conversation.skill_trial
                    revision = await session.get(SkillRevision, binding["revision"])
                    bound = [
                        {
                            "id": binding["draft_id"],
                            "revision": binding["revision"],
                            "kind": "draft",
                            **revision.definition,
                        }
                    ]
                elif conversation.agent_id:
                    identifier = conversation.agent_id.removeprefix("draft:")
                    agent = await session.get(AgentDefinition, identifier)
                    if not agent or agent.archived:
                        raise HTTPException(404, "智能体不存在")
                    if conversation.agent_id.startswith("draft:"):
                        if agent.owner_id != user.id:
                            raise HTTPException(404, "智能体不存在")
                        bound = agent.draft.get("skills", [])
                    elif agent.published_version:
                        version = await session.get(
                            AgentVersion, agent.published_version
                        )
                        bound = version.definition.get("skills", [])
            skills, included = [], set()

            async def add(binding, category, fixed=False):
                revision = await session.get(SkillRevision, binding["revision"])
                if not user_invocable(revision):
                    return
                name = revision.definition["name"]
                if fixed:
                    included.add(name)
                skills.append(
                    {
                        "id": binding["id"],
                        "revision": revision.id,
                        "name": name,
                        "description": revision.definition["description"],
                        "kind": binding.get("kind", "published"),
                        "category": category,
                    }
                )

            for binding in bound:
                await add(binding, "当前智能体", fixed=True)
            if not trial:
                rows = list(
                    await session.scalars(
                        select(Skill)
                        .outerjoin(
                            SkillInstallation,
                            and_(
                                SkillInstallation.skill_id == Skill.id,
                                SkillInstallation.owner_id == user.id,
                            ),
                        )
                        .where(
                            Skill.enabled.is_(True),
                            or_(
                                Skill.builtin.is_(True),
                                SkillInstallation.owner_id == user.id,
                            ),
                        )
                        .order_by(Skill.name)
                    )
                )
                for item in rows:
                    if item.name not in included:
                        await add(
                            {"id": item.id, "revision": item.revision}, "我安装的"
                        )
                public_revisions = {item.revision for item in rows}
                drafts = await session.scalars(
                    select(SkillDraft)
                    .where(
                        SkillDraft.owner_id == user.id,
                        SkillDraft.deleted_at.is_(None),
                    )
                    .order_by(SkillDraft.created_at.desc())
                )
                for item in drafts:
                    revision = await session.get(SkillRevision, item.revision)
                    if (
                        item.revision not in public_revisions
                        and revision.definition["name"] not in included
                    ):
                        await add(
                            {"id": item.id, "revision": item.revision, "kind": "draft"},
                            "我的草稿",
                        )
            return {"skills": skills}

    return api
