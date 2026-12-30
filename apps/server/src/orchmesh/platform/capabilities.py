"""Explicit user gestures select authorized immutable task capabilities."""

import re
from collections import defaultdict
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
from .skills import SKILL_TITLE, freeze_skills

MAX_EXPLICIT_SKILLS = 30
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


# Select individual JSON fields. Skill bodies and file contents never
# need to cross the database boundary when displaying the picker.
_SUMMARY = (
    SkillRevision.id.label("revision"),
    SKILL_TITLE,
    SkillRevision.files["usage.json"].as_string().is_not(None).label("has_example"),
    SkillRevision.definition["name"].as_string().label("name"),
    SkillRevision.definition["description"].as_string().label("description"),
    SkillRevision.definition["invocation"]["userInvocable"]
    .as_boolean()
    .label("invocable"),
)


async def _personal_choices(session, owner, names: set[str] | None = None):
    public = (
        select(Skill.id, *_SUMMARY)
        .join(SkillRevision, SkillRevision.id == Skill.revision)
        .outerjoin(
            SkillInstallation,
            and_(
                SkillInstallation.skill_id == Skill.id,
                SkillInstallation.owner_id == owner,
            ),
        )
        .where(
            Skill.enabled.is_(True),
            or_(Skill.builtin.is_(True), SkillInstallation.owner_id == owner),
        )
        .order_by(Skill.name)
    )
    private = (
        select(SkillDraft.id, *_SUMMARY)
        .join(SkillRevision, SkillRevision.id == SkillDraft.revision)
        .where(SkillDraft.owner_id == owner, SkillDraft.deleted_at.is_(None))
        .order_by(SkillDraft.created_at.desc(), SkillDraft.id)
    )
    if names is not None:
        public = public.where(Skill.name.in_(names))
        private = private.where(SkillRevision.definition["name"].as_string().in_(names))
    return (await session.execute(public)).all(), (await session.execute(private)).all()


async def _typed_choices(session, owner, names: set[str]) -> dict[str, dict]:
    """Resolve slash names before taking the locks for the selected revisions."""
    if not names:
        return {}
    public, private = await _personal_choices(session, owner, names)
    published = {item.name: item for item in public}
    drafts = defaultdict(list)
    for item in private:
        if item.invocable is not False:
            drafts[item.name].append(item)

    missing = names - published.keys() - drafts.keys()
    if missing:
        # Unknown slash text is ordinary input. Known but unavailable Skills
        # keep the existing installation and disabled-state feedback.
        enabled = await session.scalar(
            select(Skill.enabled)
            .where(Skill.name.in_(missing))
            .order_by(Skill.name)
            .limit(1)
        )
        if enabled is not None:
            raise HTTPException(
                422,
                "请先将此技能添加到我的技能。"
                if enabled
                else "此技能已停用，暂时无法使用。",
            )

    choices = {}
    for name in sorted(names - missing):
        if item := published.get(name):
            if item.invocable is False:
                continue
            kind = "published"
        else:
            if len(drafts[name]) > 1:
                raise HTTPException(409, "存在同名私有草稿，请从 / 菜单选择具体版本")
            item = drafts[name][0]
            kind = "draft"
        choices[name] = {"kind": kind, "id": item.id, "revision": item.revision}
    return choices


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
    # Picker references win ambiguous names. Count each explicit choice once,
    # including named pinned versions, but never charge implicit bindings.
    named_bindings = skill_names & bound.keys()
    typed = await _typed_choices(
        session, owner, skill_names - selected.keys() - named_bindings
    )
    if len(named_bindings | selected.keys() | typed.keys()) > MAX_EXPLICIT_SKILLS:
        raise HTTPException(422, f"每次最多显式选择 {MAX_EXPLICIT_SKILLS} 个技能。")
    for name, binding in typed.items():
        selected[name] = await explicit_skill(session, owner, binding)
    for name in named_bindings - selected.keys():
        revision = await session.get(SkillRevision, bound[name]["revision"])
        if not user_invocable(revision):
            raise HTTPException(422, "此技能不允许用户显式调用")
    bound.update(selected)
    definition["skills"] = list(bound.values())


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


async def _conversation_bindings(session, owner, conversation_id):
    if not conversation_id:
        return [], False
    conversation = (
        await session.execute(
            select(
                Conversation.agent_id,
                Conversation.skill_trial,
                Conversation.trial_revision,
                Conversation.agent_version,
            ).where(
                Conversation.id == conversation_id,
                Conversation.user_id == owner,
            )
        )
    ).one_or_none()
    if not conversation:
        raise HTTPException(404, "对话不存在")
    if trial := conversation.skill_trial:
        return [
            {"id": trial["draft_id"], "revision": trial["revision"], "kind": "draft"}
        ], True
    agent_id = conversation.agent_id
    if not agent_id:
        return [], False
    active = (
        AgentDefinition.id == agent_id,
        AgentDefinition.archived.is_(False),
    )
    if conversation.trial_revision is not None:
        stmt = select(AgentDefinition.draft["skills"]).where(
            *active,
            AgentDefinition.owner_id == owner,
            AgentDefinition.revision == conversation.trial_revision,
        )
    else:
        stmt = (
            select(AgentVersion.definition["skills"])
            .select_from(AgentDefinition)
            .join(
                AgentVersion,
                and_(
                    AgentVersion.id == AgentDefinition.published_version,
                    AgentVersion.id == conversation.agent_version,
                    AgentVersion.agent_id == AgentDefinition.id,
                ),
            )
            .where(*active)
        )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        # An owned historical window can still be viewed after an edit,
        # withdrawal or release. Never substitute the personal Skill menu.
        return [], True
    return row[0] or [], conversation.trial_revision is not None


def router(auth, db):
    api = APIRouter(prefix="/api/capabilities", tags=["capabilities"])

    @api.get("")
    async def options(
        user: Annotated[User, Depends(auth.current_user)],
        conversation_id: str | None = None,
    ) -> dict:
        async with db.sessions() as session:
            bound, restricted = await _conversation_bindings(
                session, user.id, conversation_id
            )
            skills, fixed_names = [], set()

            def add(identifier, item, kind, category):
                skills.append(
                    {
                        "id": identifier,
                        "revision": item.revision,
                        "name": item.name,
                        "description": item.description,
                        "kind": kind,
                        "category": category,
                        "has_example": item.has_example,
                        **({"title": item.title} if item.title else {}),
                    }
                )

            if bound:
                rows = await session.execute(
                    select(*_SUMMARY).where(
                        SkillRevision.id.in_([b["revision"] for b in bound])
                    )
                )
                revisions = {row.revision: row for row in rows}
                for binding in bound:
                    revision = revisions.get(binding["revision"])
                    if revision and revision.invocable is not False:
                        fixed_names.add(revision.name)
                        add(
                            binding["id"],
                            revision,
                            binding.get("kind", "published"),
                            "当前智能体",
                        )
            if not restricted:
                public, private = await _personal_choices(session, user.id)
                for item in public:
                    if item.invocable is not False and item.name not in fixed_names:
                        add(item.id, item, "published", "我安装的")
                public_revisions = {item.revision for item in public}
                for item in private:
                    if (
                        item.invocable is not False
                        and item.revision not in public_revisions
                        and item.name not in fixed_names
                    ):
                        add(item.id, item, "draft", "我的草稿")
            return {"skills": skills}

    return api
