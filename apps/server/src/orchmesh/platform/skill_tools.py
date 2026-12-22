"""Scoped Skill searches and previews for an authorized author."""

from typing import Literal

from sqlalchemy import Integer, literal, or_, select

from ..storage import Skill, SkillDraft, SkillInstallation, SkillRevision, Task
from .catalog import SUMMARY_LENGTH, page_info, search_catalog
from .skills import require_skills
from .tool_errors import PlatformToolError

Scope = Literal["mine", "current", "catalog"]
PREVIEW_CHARS = 4096
PREVIEW_FILES = 20
NOTICE = (
    "仅供查阅，不会加载技能。只有 available_in_current_task 为 true 的版本已绑定。"
    "用 scope=current 查本任务，其他个人技能需用户用 /技能名 选择。"
)


def _catalog(task: Task, scope: Scope):
    """Search metadata only. Never fetch Skill bundles for a listing."""
    installed = (
        select(SkillInstallation.skill_id)
        .where(
            SkillInstallation.owner_id == task.owner_id,
            SkillInstallation.skill_id == Skill.id,
        )
        .exists()
    )
    published = select(
        Skill.id,
        Skill.name,
        Skill.description,
        Skill.revision,
        literal("published").label("kind"),
        installed.label("installed"),
        literal(None, Integer).label("version"),
    ).where(Skill.enabled.is_(True))
    if scope == "catalog":
        return published.subquery()
    drafts = (
        select(
            SkillDraft.id,
            SkillRevision.definition["name"].as_string(),
            SkillRevision.definition["description"].as_string(),
            SkillDraft.revision,
            literal("draft"),
            literal(False),
            SkillDraft.version,
        )
        .join(SkillRevision, SkillRevision.id == SkillDraft.revision)
        .where(SkillDraft.owner_id == task.owner_id, SkillDraft.deleted_at.is_(None))
    )
    return (
        published.where(or_(Skill.builtin.is_(True), installed))
        .union_all(drafts)
        .subquery()
    )


def _summary(task: Task, item: dict) -> dict:
    """Expose only the selected summary, not the entire frozen task catalog."""
    kind = item.get("kind", "published")
    return {
        "id": item["id"],
        "revision": item["revision"],
        "kind": kind,
        "name": item["name"],
        "description": item.get("description", "")[:SUMMARY_LENGTH],
        **({"version": item["version"]} if item.get("version") is not None else {}),
        **(
            {"installed": item["installed"]}
            if "installed" in item and kind == "published"
            else {}
        ),
        "available_in_current_task": any(
            bound.get("kind", "published") == kind
            and bound["id"] == item["id"]
            and bound["revision"] == item["revision"]
            for bound in task.definition.get("skills", [])
        ),
    }


async def search(
    session, task: Task, scope: Scope, query: str, limit: int, offset: int
):
    if scope == "current":
        # May contain versions since uninstalled or superseded in the live catalog.
        terms = query.casefold().split()
        matching = sorted(
            (
                row
                for row in task.definition.get("skills", [])
                if all(
                    term in (row["name"] + " " + row.get("description", "")).casefold()
                    for term in terms
                )
            ),
            key=lambda row: (row["name"], row["id"]),
        )
        items = matching[offset : offset + limit]
        page = page_info(len(matching), limit, offset)
    else:
        items, page = await search_catalog(
            session, _catalog(task, scope), query, limit, offset
        )
    return {
        **({"source": "skill_marketplace"} if scope == "catalog" else {}),
        "scope": scope,
        "query": query,
        **page,
        "skills": [_summary(task, item) for item in items],
        "notice": NOTICE,
    }


async def preview(
    session,
    task: Task,
    scope: Scope,
    identifier: str | None,
    skill_name: str | None,
    content_offset: int,
    file_offset: int,
):
    if not identifier and not skill_name:
        raise PlatformToolError(
            "SKILL_SELECTOR_REQUIRED", "请提供技能 id 或准确的 name。"
        )
    if scope == "current":
        matches = [
            row
            for row in task.definition.get("skills", [])
            if (not identifier or row["id"] == identifier)
            and (not skill_name or row["name"] == skill_name)
        ]
    else:
        catalog = _catalog(task, scope)
        stmt = select(catalog)
        if identifier:
            stmt = stmt.where(catalog.c.id == identifier)
        if skill_name:
            stmt = stmt.where(catalog.c.name == skill_name)
        rows = await session.execute(stmt.limit(2))
        matches = [dict(row) for row in rows.mappings()]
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
    if scope == "current":
        await require_skills(session, task)
    elif item.get("kind") == "draft":
        draft = await session.get(
            SkillDraft,
            item["id"],
            with_for_update={"read": True},
            populate_existing=True,
        )
        if (
            not draft
            or draft.deleted_at
            or draft.owner_id != task.owner_id
            or draft.revision != item["revision"]
            or (
                draft.source_task_id != task.id
                and not _summary(task, item)["available_in_current_task"]
            )
        ):
            raise PlatformToolError(
                "SKILL_NOT_SELECTED", "请用户用 /技能名 选择私有草稿后再查阅。"
            )
    revision = await session.get(SkillRevision, item["revision"])
    if not revision:
        raise PlatformToolError(
            "SKILL_SNAPSHOT_UNAVAILABLE", "技能版本快照缺失，请联系管理员检查。"
        )
    content = revision.definition["content"]
    content_end = content_offset + PREVIEW_CHARS
    files = []
    chars = 0
    for path in sorted(revision.files)[file_offset : file_offset + PREVIEW_FILES]:
        chars += len(path)
        if files and chars > PREVIEW_CHARS:
            break
        files.append(path)
    file_end = file_offset + len(files)
    return {
        "scope": scope,
        **_summary(task, item),
        "preview_only": True,
        "definition": {"content": content[content_offset:content_end]},
        "next_content_offset": content_end if content_end < len(content) else None,
        "files": files,
        "next_file_offset": file_end if file_end < len(revision.files) else None,
        "notice": NOTICE,
    }
