"""Read-only authoring tools for default assistant sessions."""

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, case, func, or_, select

from ..storage import (
    AgentDefinition,
    Conversation,
    Skill,
    SkillDraft,
    SkillInstallation,
    SkillRevision,
)
from .authoring import agent_author
from .skills import export
from .tool_errors import PlatformToolError, validate_tool_arguments


class SkillSearch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(default="", max_length=200)
    limit: int = Field(default=10, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


async def find_skill(session, owner, args):
    search = validate_tool_arguments(SkillSearch, args)
    filters: list[ColumnElement[bool]] = [Skill.enabled.is_(True)]
    for term in search.query.split():
        filters.append(
            or_(
                Skill.name.icontains(term, autoescape=True),
                Skill.description.icontains(term, autoescape=True),
            )
        )
    total = await session.scalar(
        select(func.count()).select_from(Skill).where(*filters)
    )
    rows = await session.scalars(
        select(Skill)
        .where(*filters)
        .order_by(
            case((Skill.name == search.query.lower(), 0), else_=1),
            Skill.name,
            Skill.id,
        )
        .offset(search.offset)
        .limit(search.limit)
    )
    installed = set(
        await session.scalars(
            select(SkillInstallation.skill_id).where(
                SkillInstallation.owner_id == owner
            )
        )
    )
    skills = [{**export(item), "installed": item.id in installed} for item in rows]
    return {
        "source": "skill_marketplace",
        "query": search.query,
        "total": total,
        "limit": search.limit,
        "offset": search.offset,
        "has_more": search.offset + len(skills) < (total or 0),
        "skills": skills,
        "notice": (
            "以下是公共技能市场的搜索结果，包含可安装或绑定给智能体的候选，"
            "不代表当前任务已注册或加载这些技能。"
            "可用 inspect_skill(id, scope=catalog) 预览候选说明，"
            "使用返回的 id 和 revision 配置智能体绑定。"
            "搜索只返回目录信息，不安装、不注册、不加载技能，也不搜索私有草稿。"
        ),
    }


async def skill_choices(session, task, scope):
    if scope == "current":
        return [
            {**binding, "kind": binding.get("kind", "published")}
            for binding in task.definition.get("skills", [])
        ]
    if scope not in ("mine", "catalog"):
        raise PlatformToolError(
            "INVALID_SKILL_SCOPE", "scope 只能是 mine、current 或 catalog。"
        )
    installed = set(
        await session.scalars(
            select(SkillInstallation.skill_id).where(
                SkillInstallation.owner_id == task.owner_id
            )
        )
    )
    query = select(Skill).where(Skill.enabled.is_(True)).order_by(Skill.name)
    if scope == "mine":
        query = query.where(or_(Skill.builtin.is_(True), Skill.id.in_(installed)))
    result = [
        {**export(item), "kind": "published", "installed": item.id in installed}
        for item in await session.scalars(query)
    ]
    if scope == "mine":
        drafts = await session.scalars(
            select(SkillDraft).where(
                SkillDraft.owner_id == task.owner_id, SkillDraft.deleted_at.is_(None)
            )
        )
        for draft in drafts:
            revision = await session.get(SkillRevision, draft.revision)
            if revision:
                result.append(
                    {
                        "id": draft.id,
                        "revision": revision.id,
                        "name": revision.definition["name"],
                        "description": revision.definition["description"],
                        "kind": "draft",
                        "version": draft.version,
                    }
                )
    return result


SKILL_QUERY_NOTICE = (
    "这是技能查询或预览，不会注册或加载技能。"
    "mine 是本人创建或安装的技能及系统内置技能；"
    "catalog 是公共技能市场的候选，不能据此声称自己能加载其中全部技能。"
    "只有 current_task_skills 中的版本可用 read 读 /skills/技能名/SKILL.md。"
    "其他个人技能需要用户在消息中用 /技能名 显式选择。"
    "私有草稿可由作者显式调用，无须先发布。"
)


async def manage(session, task, name, args):
    saved = task
    conversation = (
        await session.get(Conversation, saved.conversation_id) if saved else None
    )
    if (
        not saved
        or saved.owner_id != task.owner_id
        or not agent_author(saved, conversation)
    ):
        raise PlatformToolError(
            "AUTHORING_UNAVAILABLE",
            (
                "Agent configuration authoring unavailable; use your default "
                "OrchMesh conversation."
            ),
        )
    scope = args.get("scope", "catalog" if name == "find_skill" else "mine")
    if name == "find_skill" and scope == "catalog":
        return await find_skill(
            session, saved.owner_id, {k: v for k, v in args.items() if k != "scope"}
        )
    if name in ("find_skill", "inspect_skill"):
        rows = await skill_choices(session, saved, scope)
        current = await skill_choices(session, saved, "current")
        current_versions = {
            (item["kind"], item["id"], item["revision"]) for item in current
        }
        entries = [
            {
                **row,
                "available_in_current_task": (
                    row["kind"],
                    row["id"],
                    row["revision"],
                )
                in current_versions,
            }
            for row in rows
        ]
        result = {
            "scope": scope,
            "current_task_skills": current,
            "notice": SKILL_QUERY_NOTICE,
        }
        if name == "find_skill":
            search = validate_tool_arguments(
                SkillSearch, {k: v for k, v in args.items() if k != "scope"}
            )
            matching = [
                x
                for x in entries
                if all(
                    w in (x["name"] + " " + x.get("description", "")).casefold()
                    for w in search.query.casefold().split()
                )
            ]
            end = search.offset + search.limit
            return {
                **result,
                "skills": matching[search.offset : end],
                "total": len(matching),
                "offset": search.offset,
                "limit": search.limit,
                "has_more": len(matching) > end,
            }
        identifier, skill_name = args.get("id"), args.get("name")
        if not identifier and not skill_name:
            raise PlatformToolError(
                "SKILL_SELECTOR_REQUIRED", "请提供技能 id 或准确的 name。"
            )
        matches = [
            row
            for row in entries
            if (not identifier or row["id"] == identifier)
            and (not skill_name or row["name"] == skill_name)
        ]
        if not matches:
            raise PlatformToolError(
                "SKILL_NOT_FOUND_IN_SCOPE",
                f"在 {scope} 范围中找不到匹配技能（默认 mine 仅查我的技能）。"
                "请核对并原样复制完整 ID，或用 name 指定准确名称。",
            )
        if len(matches) > 1:
            raise PlatformToolError(
                "AMBIGUOUS_SKILL_NAME", "所选范围存在同名技能，请用具体 id 选择。"
            )
        item = matches[0]
        revision = await session.get(SkillRevision, item["revision"])
        if not revision:
            raise PlatformToolError(
                "SKILL_SNAPSHOT_UNAVAILABLE", "技能版本快照缺失，请联系管理员检查。"
            )
        return {
            **result,
            **item,
            "preview_only": True,
            "definition": revision.definition,
            "files": list(revision.files),
        }
    if name == "list_agent_drafts":
        rows = (
            await session.scalars(
                select(AgentDefinition).where(
                    AgentDefinition.owner_id == task.owner_id,
                    AgentDefinition.archived.is_(False),
                )
            )
        ).all()
        return {"agents": [{"id": row.id, "draft": row.draft} for row in rows]}
    if name == "list_mcp_servers":
        from .mcp import agent_mcp_choices

        # Keep an authoring lookup from putting an entire deferred catalog back
        # into the model context. The connection editor retains the full probe.
        choices = await agent_mcp_choices(session, task.owner_id)
        terms = args.get("query", "").casefold().split()
        selected = []
        for choice in choices:
            matches = [
                t
                for t in choice["tools"]
                if all(
                    term in (t["name"] + " " + t["description"]).casefold()
                    for term in terms
                )
            ]
            if terms and not matches and not all(t in choice["name"] for t in terms):
                continue
            selected.append(
                {
                    **choice,
                    "tool_count": len(choice["tools"]),
                    "has_more": len(matches) > 5,
                    "tools": [
                        {"name": t["name"], "description": t["description"][:240]}
                        for t in matches[:5]
                    ],
                }
            )
        return {"mcps": selected}
    raise ValueError("Unknown authoring tool")
