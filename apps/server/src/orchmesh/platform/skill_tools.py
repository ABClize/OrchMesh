"""Configuration reads for authoring; public writes require a legacy admin task."""

import tempfile
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ColumnElement, case, func, or_, select

from ..storage import (
    AgentDefinition,
    Conversation,
    Skill,
    SkillDraft,
    SkillInstallation,
    SkillRevision,
    Task,
    ToolReceipt,
    User,
)
from .authoring import agent_author, legacy_builder
from .skills import SourceImport, export, import_source, safe_path, store, unpack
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
    "只有 current_task_skills 中的版本已注册到本次任务，可由原生 skill 工具按需加载；"
    "其他个人技能需要用户在消息中用 /技能名 显式选择。"
    "私有草稿可由作者显式调用，无须先发布。"
)


async def manage(engine, task, name, args, key):
    async with engine.db.sessions.begin() as session:
        saved = await session.get(Task, task.id)
        conversation = (
            await session.get(Conversation, saved.conversation_id) if saved else None
        )
        owner = await session.get(User, task.owner_id)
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
        if name == "find_skill":
            return await find_skill(session, saved.owner_id, args)
        # Older admitted workers can finish calls using their original schema.
        if name in ("list_skills", "inspect_skill"):
            scope = args.get("scope", "mine")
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
            if name == "list_skills":
                return {**result, "skills": entries}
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

            return {"mcps": await agent_mcp_choices(session, task.owner_id)}
        if (
            not owner
            or not owner.is_superuser
            or not legacy_builder(saved, conversation)
        ):
            raise PlatformToolError(
                "ADMINISTRATOR_REQUIRED",
                (
                    "Administrator permission required; use save_skill_draft for "
                    "a private draft."
                ),
            )
        if name == "import_skill":
            result = await import_source(
                session, engine.settings, SourceImport.model_validate(args)
            )
            session.add(ToolReceipt(id=key, task_id=task.id, result=result))
            return result
        item = await session.get(Skill, args["id"])
        if not item:
            raise PlatformToolError(
                "SKILL_NOT_FOUND",
                "Skill not found; search again with find_skill and copy its id.",
            )
        revision = await session.get(SkillRevision, item.revision)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            unpack(revision.files, root)
            path = root / safe_path(args["path"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(args["content"])
            result = await store(
                session, engine.settings, root, item.source, item.id, args["revision"]
            )

            session.add(ToolReceipt(id=key, task_id=task.id, result=result))
            return result
