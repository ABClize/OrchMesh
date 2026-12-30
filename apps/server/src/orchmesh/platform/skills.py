"""Public skill catalog, immutable bundles and creator-scoped management."""

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import signal
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Annotated

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    Skill,
    SkillDraft,
    SkillInstallation,
    SkillPublication,
    SkillRevision,
    Task,
    User,
)
from .tool_errors import PlatformToolError

MAX_BYTES = 25 * 1024 * 1024
BUILTIN_PROTECTED = "系统内置技能随应用提供，不能修改、停用、删除或移除。"

# Messages are owned by the platform. Never echo parser logs, paths or YAML.
VALIDATION_MESSAGES = {
    "SKILL_FRONTMATTER_REQUIRED": (
        "SKILL.md 缺少 YAML 元信息；请在文件开头用两行 --- "
        "包围 name 和 description 字段，再保存。"
    ),
    "SKILL_METADATA_REQUIRED": (
        "SKILL.md 的 YAML 元信息需要 name 和 description 两个非空字符串；"
        "请补齐缺少的字段或修正其类型，再保存。"
    ),
    "SKILL_YAML_INVALID": (
        "SKILL.md 的 YAML 元信息语法无效；请检查 --- 之间的缩进、"
        "冒号、引号和列表是否完整，再保存。"
    ),
    "SKILL_NAME_INVALID": (
        "SKILL.md 的 name 格式无效；只使用小写英文字母或数字，"
        "可用单个连字符 - 连接；不能含汉字、大写、下划线或空格，"
        "首尾不能是连字符。"
    ),
    "SKILL_INVOCATION_INVALID": (
        "SKILL.md 的调用配置无效；user-invocable 和 "
        "disable-model-invocation 必须使用 true/false 布尔值，"
        "字段名使用上述横线写法。"
    ),
}


class SourceImport(BaseModel):
    source: str = Field(min_length=1, max_length=2000)
    name: str = Field(min_length=1, max_length=128)
    replace_id: str | None = None
    revision: str | None = None


class FileEdit(BaseModel):
    path: str
    content: str = Field(max_length=1_000_000)
    revision: str


class SkillState(BaseModel):
    enabled: bool
    revision: str


def safe_path(value: str) -> str:
    p = PurePosixPath(value)
    if (
        not p.parts
        or "\x00" in value
        or p.is_absolute()
        or ".." in p.parts
        or "\\" in value
    ):
        raise ValueError("Invalid skill resource path")
    return str(p)


async def download_skill(settings, source: str, name: str, root: Path):
    """Administrator-only import. No API credentials or user dotfiles reach the CLI."""
    cli = settings.skills_cli
    if not cli.is_file():
        raise ValueError("技能导入工具尚未安装，请管理员运行 make setup。")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(root),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ALLOW_PROTOCOL": "https",
        "DISABLE_TELEMETRY": "1",
        "DO_NOT_TRACK": "1",
    }
    if proxy := settings.http_proxy.get_secret_value():
        env["HTTPS_PROXY"] = proxy
    process = await asyncio.create_subprocess_exec(
        "node",
        str(cli.resolve()),
        "add",
        source,
        "--skill",
        name,
        "--agent",
        "universal",
        "--copy",
        "--yes",
        "--json",
        cwd=root,
        env=env,
        start_new_session=True,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(process.wait(), 120)
    except BaseException as exc:
        if process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
        if isinstance(exc, TimeoutError):
            raise ValueError("下载技能超时，请检查来源地址。") from None
        raise
    if process.returncode:
        raise ValueError("技能导入失败，请检查来源和名称。")


def invalid(code: str):
    return PlatformToolError(code, VALIDATION_MESSAGES[code])


def metadata(text: str) -> dict:
    # Require a name before handing the document to Harness. It otherwise infers
    # one from a temporary directory, which is not a stable public Skill identity.
    header = re.match(r"^---[ \t]*\n(.*?)^---[ \t]*(?:\n|$)", text, re.M | re.S)
    if not header:
        raise invalid("SKILL_FRONTMATTER_REQUIRED")
    front = header[1]
    if len(front.encode()) > 64 * 1024:
        raise invalid("SKILL_YAML_INVALID")
    try:
        if any(
            isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken))
            for t in yaml.scan(front)
        ):
            raise invalid("SKILL_YAML_INVALID")
        node = yaml.compose(front, Loader=yaml.BaseLoader)
        if not isinstance(node, yaml.MappingNode):
            raise invalid("SKILL_METADATA_REQUIRED")
        keys = [k.value for k, v in node.value if isinstance(k, yaml.ScalarNode)]
        if len(keys) != len(node.value) or len(set(keys)) != len(keys):
            raise invalid("SKILL_YAML_INVALID")
        meta = yaml.load(front, Loader=yaml.BaseLoader)
    except (yaml.YAMLError, RecursionError):
        raise invalid("SKILL_YAML_INVALID") from None
    if not all(
        isinstance(meta.get(k), str) and meta[k].strip()
        for k in ("name", "description")
    ):
        raise invalid("SKILL_METADATA_REQUIRED")
    if len(meta["name"]) > 64 or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", meta["name"]
    ):
        raise invalid("SKILL_NAME_INVALID")
    for flag in ("user-invocable", "disable-model-invocation"):
        if (
            flag.replace("-", "_") in meta
            or flag in meta
            and str(meta[flag]).lower() not in ("true", "false")
        ):
            raise invalid("SKILL_INVOCATION_INVALID")
    return meta


async def parse_bundle(document: bytes) -> dict:
    from pydantic_ai.workspaces import LocalWorkspaceBackend
    from pydantic_ai_harness.skills import Skills

    try:
        text = document.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeError:
        raise invalid("SKILL_YAML_INVALID") from None
    meta = metadata(text)
    # Only the one Markdown file enters the official loader. This management
    # backend is never available to the Agent, its tools or any package code.
    with tempfile.TemporaryDirectory(prefix="orchmesh-parse-") as temporary:
        folder = Path(temporary) / meta["name"]
        folder.mkdir(mode=0o700)
        (folder / "SKILL.md").write_text(text, encoding="utf-8")
        catalog = await Skills(".").load(LocalWorkspaceBackend(temporary))
    if len(catalog.skills) != 1:
        raise invalid("SKILL_YAML_INVALID")
    skill = catalog.skills[0]
    ignored = set(skill.ignored_behavioral_fields) | (
        set(meta) & {"hooks", "context", "agent", "allowed-tools"}
    )
    return {
        "name": skill.name,
        "description": skill.description,
        "content": skill.body,
        "invocation": {
            "userInvocable": skill.user_invocable,
            "modelInvocable": skill.model_invocable,
        },
        **({"metadata": meta["metadata"]} if "metadata" in meta else {}),
        "warnings": [f"未映射的专属配置：{k}" for k in sorted(ignored)],
    }


def pack(directory: Path) -> dict[str, str]:
    files = {}
    total = 0
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValueError("Skill 包不能包含符号链接")
        if not path.is_file():
            continue
        data = path.read_bytes()
        total += len(data)
        if total > MAX_BYTES or len(files) >= 1000:
            raise ValueError("Skill 包超过 25 MiB 或 1000 个文件")
        files[safe_path(path.relative_to(directory).as_posix())] = base64.b64encode(
            data
        ).decode()
    if "SKILL.md" not in files:
        raise ValueError("Skill 包缺少 SKILL.md")
    return files


def unpack(files: dict[str, str], directory: Path):
    for name, data in files.items():
        target = directory / safe_path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(base64.b64decode(data, validate=True))


async def prepare_bundle(directory: Path) -> SkillRevision:
    files = await asyncio.to_thread(pack, directory)
    definition = await parse_bundle(base64.b64decode(files["SKILL.md"]))
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return SkillRevision(id=digest, files=files, definition=definition)


async def snapshot(session, settings, directory: Path | SkillRevision) -> SkillRevision:
    bundle = (
        directory
        if isinstance(directory, SkillRevision)
        else await prepare_bundle(directory)
    )
    digest = bundle.id
    # Concurrent uploads of identical bytes share one immutable bundle.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
    await session.execute(
        insert(SkillRevision)
        .values(
            id=digest,
            files=bundle.files,
            definition=bundle.definition,
        )
        .on_conflict_do_nothing(index_elements=["id"])
    )
    return await session.get(SkillRevision, digest)


async def publish_revision(session, identifier: str, revision: str):
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
    await session.execute(
        insert(SkillPublication)
        .values(
            skill_id=identifier,
            revision=revision,
        )
        .on_conflict_do_nothing()
    )


def extract_upload(data: bytes, filename: str, root: Path) -> Path:
    if filename.endswith(".md"):
        (root / "SKILL.md").write_bytes(data)
    else:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > 1000 or sum(x.file_size for x in entries) > MAX_BYTES:
                raise ValueError("解压后超过 25 MiB 或 1000 个文件")
            for entry in entries:
                name = safe_path(entry.filename)
                kind = (entry.external_attr >> 16) & 0o170000
                if kind not in (0, 0o100000, 0o040000):
                    raise ValueError("不支持符号链接或特殊文件")
                if not entry.is_dir():
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(entry))
    candidates = list(root.rglob("SKILL.md"))
    if len(candidates) != 1:
        raise ValueError("请上传包含一个 SKILL.md 的 ZIP 包或单独的 SKILL.md")
    return candidates[0].parent


async def store(session, settings, directory, source, replace_id=None, expected=None):
    existing = (
        await session.get(
            Skill, replace_id, with_for_update=True, populate_existing=True
        )
        if replace_id
        else None
    )
    if replace_id and not existing:
        raise ValueError("Skill 不存在")
    if existing and existing.builtin:
        raise ValueError(BUILTIN_PROTECTED)
    revision = await snapshot(session, settings, directory)
    definition, digest = revision.definition, revision.id
    if existing and expected != existing.revision:
        raise ValueError("Skill 已更新，请重新读取后再编辑")
    conflict = await session.scalar(
        select(Skill).where(Skill.name == definition["name"])
    )
    if conflict and (not existing or conflict.id != existing.id):
        raise ValueError("同名 Skill 已存在，请使用更新或替换入口")
    if existing and existing.name != definition["name"]:
        raise ValueError("更新不能改变 Skill 名称，请作为新 Skill 导入")
    item = existing or Skill(id=str(uuid.uuid4()), name=definition["name"])
    item.description = definition["description"]
    item.revision, item.source = digest, source
    if not existing:
        item.enabled = True
        session.add(item)
    await session.flush()
    await publish_revision(session, item.id, digest)
    return export(item)


# UI metadata belongs to a revision. Catalogs never need to fetch bundle files.
SKILL_TITLE = SkillRevision.definition["metadata"]["title"].as_string().label("title")


def export(item):
    return {
        key: getattr(item, key)
        for key in (
            "id",
            "name",
            "description",
            "source",
            "revision",
            "enabled",
            "builtin",
        )
    }


async def draft_users(session: AsyncSession, identifier: str) -> list[AgentDefinition]:
    agents = await session.scalars(
        select(AgentDefinition)
        .where(AgentDefinition.archived.is_(False))
        .order_by(AgentDefinition.name, AgentDefinition.id)
    )
    return [
        agent
        for agent in agents
        if any(binding["id"] == identifier for binding in agent.draft.get("skills", []))
    ]


async def import_source(db, settings, body: SourceImport):
    if body.replace_id:
        async with db.sessions() as session:
            target = await session.get(Skill, body.replace_id)
        if target and target.builtin:
            raise ValueError(BUILTIN_PROTECTED)
    # Deliberately reject local paths / arbitrary CLI flags from remote callers.
    if not (
        body.source.startswith("https://")
        or (
            len(body.source.split("/")) == 2
            and all(
                part
                and all(c.isalnum() or c in "-_." for c in part)
                and part not in (".", "..")
                for part in body.source.split("/")
            )
        )
    ):
        raise ValueError("来源需为 HTTPS 地址或 owner/repository")
    if "://" in body.source:
        from urllib.parse import urlsplit

        value = urlsplit(body.source)
        if (
            not value.hostname
            or value.username
            or value.password
            or value.query
            or value.fragment
        ):
            raise ValueError("请使用不含凭据和查询参数的 HTTPS 仓库地址。")
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", body.name):
        raise ValueError("无效 Skill 名称")
    with tempfile.TemporaryDirectory(prefix="orchmesh-skills-") as temporary:
        root = Path(temporary)
        await download_skill(settings, body.source, body.name, root)
        candidates = list((root / ".agents" / "skills").glob("*/SKILL.md"))
        if len(candidates) != 1:
            raise ValueError("请选择来源中的一个明确 Skill")
        if not candidates[0].resolve().is_relative_to(root):
            raise ValueError("技能路径非法")
        prepared = await prepare_bundle(candidates[0].parent)
        async with db.sessions.begin() as session:
            return await store(
                session, settings, prepared, body.source, body.replace_id, body.revision
            )


async def freeze_skills(session, bindings: list[dict]) -> list[dict]:
    result, names = [], set()
    for binding in bindings:
        # Bindings and catalog deletion share this lock boundary. A deletion
        # cannot pass the draft reference check while a new binding is admitted.
        item = await session.get(
            Skill, binding["id"], with_for_update={"read": True}, populate_existing=True
        )
        revision = await session.get(SkillRevision, binding["revision"])
        if (
            not item
            or not item.enabled
            or not revision
            or revision.definition["name"] != item.name
            or (
                revision.id != item.revision
                and not await session.get(SkillPublication, (item.id, revision.id))
            )
        ):
            raise ValueError("Skill 不可用，请重新选择绑定")
        if item.name in names:
            raise ValueError("同一 Agent 不能绑定重复名称的 Skill")
        names.add(item.name)
        result.append(
            {
                "id": item.id,
                "revision": revision.id,
                "name": item.name,
                "description": revision.definition["description"],
            }
        )
    return result


async def default_assistant_skills(session: AsyncSession, owner) -> list[dict]:
    items = await session.scalars(
        select(Skill)
        .where(
            Skill.builtin.is_(True),
            Skill.enabled.is_(True),
        )
        .order_by(Skill.name)
        .with_for_update(read=True)
    )
    return await freeze_skills(
        session, [{"id": item.id, "revision": item.revision} for item in items]
    )


def published_revision():
    """Match the current revision or an explicitly published older bundle."""
    published = (
        select(SkillPublication)
        .where(
            SkillPublication.skill_id == Skill.id,
            SkillPublication.revision == SkillRevision.id,
        )
        .exists()
    )
    return (Skill.revision == SkillRevision.id) | published


async def available_skills(
    session: AsyncSession, task: Task, *, historical: bool = False
) -> set:
    """Check bound packages in bulk, never fetch source files or private drafts."""
    bindings = {
        (b["id"], b["revision"])
        for b in task.definition.get("skills", [])
        if b.get("kind") != "draft"
    }
    if not bindings:
        return set()
    pinned = (task.version.definition if task.version else {}).get("skills", [])
    version_pairs = {(b["id"], b["revision"]) for b in pinned}
    installed = select(SkillInstallation.skill_id).where(
        SkillInstallation.owner_id == task.owner_id
    )
    available = await session.execute(
        select(Skill.id, SkillRevision.id, Skill.builtin, Skill.id.in_(installed))
        .join(SkillRevision, Skill.name == SkillRevision.definition["name"].as_string())
        .where(
            Skill.enabled.is_(True),
            Skill.id.in_([sid for sid, _ in bindings]),
            SkillRevision.id.in_([rev for _, rev in bindings]),
            published_revision(),
        )
        .with_for_update(read=True, of=Skill)
    )
    # Uninstall affects future selection and recall, not the admitted task.
    return {
        (sid, revision)
        for sid, revision, builtin, selected in available
        if (sid, revision) in bindings
        and (not historical or builtin or selected or (sid, revision) in version_pairs)
    }


async def require_skills(session: AsyncSession, task: Task) -> None:
    """An immutable revision still needs a live publication or private owner."""
    bindings = task.definition.get("skills", [])
    public = await available_skills(session, task)
    for item in bindings:
        if item.get("kind") == "draft":
            draft = await session.get(
                SkillDraft,
                item["id"],
                with_for_update={"read": True},
                populate_existing=True,
            )
            if (
                draft
                and draft.owner_id == task.owner_id
                and not draft.deleted_at
                and task.kind == "chat"
            ):
                continue
        elif (item["id"], item["revision"]) in public:
            continue
        raise PlatformToolError("SKILL_REVOKED", "技能已下架或不可访问，请重新选择。")


async def bound_packages(
    session: AsyncSession, bindings: list[dict]
) -> list[SkillRevision]:
    """Resolve already-authorized immutable packages for both reading and staging."""
    if not bindings:
        return []
    revisions = {
        r.id: r
        for r in await session.scalars(
            select(SkillRevision).where(
                SkillRevision.id.in_([b["revision"] for b in bindings])
            )
        )
    }
    packages = []
    names = set()
    for item in bindings:
        rev = revisions.get(item["revision"])
        if not rev or item["name"] != rev.definition["name"] or item["name"] in names:
            raise ValueError("任务绑定的技能版本不一致")
        packages.append(rev)
        names.add(item["name"])
    return packages


def router(auth, manager):
    from .revocation import stop_affected

    settings, db = manager.settings, manager.db
    api = APIRouter(prefix="/api/skills", tags=["skills"])

    def admin(user):
        if not user.is_superuser:
            raise HTTPException(403, "仅管理员可以修改公共 Skill 库")

    @api.get("")
    async def listing(user=Depends(auth.current_user)) -> list[dict]:
        async with db.sessions() as session:
            rows = await session.execute(
                select(Skill, SKILL_TITLE)
                .join(SkillRevision, Skill.revision == SkillRevision.id)
                .order_by(Skill.name)
            )
            installed = set(
                await session.scalars(
                    select(SkillInstallation.skill_id).where(
                        SkillInstallation.owner_id == user.id
                    )
                )
            )
            return [
                {
                    **export(row),
                    **({"title": title} if title else {}),
                    "installed": row.builtin or row.id in installed,
                }
                for row, title in rows
            ]

    @api.get("/{identifier}")
    async def detail(
        identifier: str, revision: str | None = None, user=Depends(auth.current_user)
    ) -> dict:
        async with db.sessions() as session:
            item = await session.get(Skill, identifier)
            if not item or not (
                item.enabled or user.is_superuser or user.id == item.author_id
            ):
                raise HTTPException(404, "技能不存在或已删除。")
            rev = await session.get(SkillRevision, revision or item.revision)
            if (
                not rev
                or rev.definition["name"] != item.name
                or (
                    rev.id != item.revision
                    and not await session.get(SkillPublication, (item.id, rev.id))
                )
            ):
                raise HTTPException(404, "Skill 版本不存在")
            agents = await draft_users(session, identifier)
            meta = rev.definition.get("metadata")
            title = meta.get("title") if isinstance(meta, dict) else None
            return {
                **export(item),
                **({"title": title} if isinstance(title, str) else {}),
                "installed": item.builtin
                or await session.get(SkillInstallation, (user.id, item.id)) is not None,
                "author_id": str(item.author_id) if item.author_id else None,
                "definition": rev.definition,
                "revision": rev.id,
                "files": rev.files,
                "used_by": [
                    {"id": a.id, "name": a.name}
                    for a in agents
                    if a.owner_id == user.id or user.is_superuser
                ],
            }

    @api.post("/import")
    async def online(body: SourceImport, user=Depends(auth.current_user)) -> dict:
        admin(user)
        try:
            return await import_source(db, settings, body)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.post("/upload")
    async def upload(
        file: UploadFile,
        replace_id: str | None = None,
        revision: str | None = None,
        user=Depends(auth.current_user),
    ) -> dict:
        admin(user)
        data = await file.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(413, "上传限 10 MiB")
        try:
            with tempfile.TemporaryDirectory() as temporary:
                directory = extract_upload(data, file.filename or "", Path(temporary))
                async with db.sessions.begin() as session:
                    return await store(
                        session,
                        settings,
                        directory,
                        "upload",
                        replace_id,
                        revision,
                    )
        except (ValueError, zipfile.BadZipFile) as e:
            raise HTTPException(422, str(e)) from None

    @api.put("/{identifier}/file")
    async def edit(
        identifier: str, body: FileEdit, user=Depends(auth.current_user)
    ) -> dict:
        admin(user)
        try:
            async with db.sessions.begin() as session:
                item = await session.get(Skill, identifier)
                if not item:
                    raise ValueError("Skill 不存在")
                rev = await session.get(SkillRevision, item.revision)
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    unpack(rev.files, root)
                    target = root / safe_path(body.path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(body.content)
                    return await store(
                        session, settings, root, item.source, identifier, body.revision
                    )
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @api.put("/{identifier}/state")
    async def state(
        identifier: str,
        body: SkillState,
        user=Depends(auth.current_user),
        emergency: bool = False,
    ) -> dict:
        admin(user)
        if emergency and body.enabled:
            raise HTTPException(422, "紧急停用不能同时启用技能。")
        async with db.sessions.begin() as session:
            item = await session.get(Skill, identifier, with_for_update=True)
            if not item:
                raise HTTPException(404)
            if item.builtin:
                raise HTTPException(409, BUILTIN_PROTECTED)
            if item.revision != body.revision:
                raise HTTPException(409, "Skill 已更新")
            item.enabled = body.enabled
            result = export(item)
            if emergency:
                result["stopping"] = await stop_affected(
                    session,
                    manager,
                    lambda task: (
                        any(
                            b["id"] == identifier and b.get("kind") != "draft"
                            for b in task.definition.get("skills", [])
                        )
                        or any(
                            identifier in b["skills"] for b in task.all_workflow_grants
                        )
                    ),
                    owner=None,
                )
            return result

    @api.delete("/{identifier}")
    async def delete_skill(
        identifier: str,
        revision: Annotated[str, Query(min_length=1, max_length=64)],
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict[str, str]:
        admin(user)
        async with db.sessions.begin() as session:
            item = await session.get(Skill, identifier, with_for_update=True)
            if not item:
                raise HTTPException(404, "技能不存在或已删除。")
            if item.builtin:
                raise HTTPException(409, BUILTIN_PROTECTED)
            if item.revision != revision:
                raise HTTPException(409, "技能内容已更新，请关闭弹窗后重新打开再删除。")
            agents = await draft_users(session, identifier)
            if agents:
                names = "、".join(f"“{agent.name}”" for agent in agents[:5])
                suffix = f"等 {len(agents)} 个智能体" if len(agents) > 5 else ""
                raise HTTPException(
                    409, f"请先从智能体草稿 {names}{suffix} 中移除此技能，再删除。"
                )
            # Immutable revisions belong to published versions and admitted Tasks.
            # Removing a catalog entry must never remove their execution inputs.
            await session.delete(item)
        return {"id": identifier, "status": "deleted"}

    return api
