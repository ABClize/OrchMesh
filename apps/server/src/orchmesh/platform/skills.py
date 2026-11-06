"""Public skill catalog, immutable bundles and creator-scoped management."""

import asyncio
import base64
import hashlib
import io
import json
import os
import shutil
import signal
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    Skill,
    SkillInstallation,
    SkillPublication,
    SkillRevision,
    User,
)
from .tool_errors import PlatformToolError

MAX_BYTES = 25 * 1024 * 1024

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


async def subprocess_json(settings, script: str, *args: str, cwd=None):
    process = await asyncio.create_subprocess_exec(
        "node",
        str(settings.runtime_dir / script),
        *args,
        cwd=cwd,
        env={**os.environ, "DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"},
        start_new_session=True,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), 120)
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)
        await process.wait()
        raise
    if process.returncode:
        if script == "skill-probe.mjs" and process.returncode == 2:
            try:
                diagnostic = json.loads(output)
            except (ValueError, UnicodeError):
                diagnostic = None
            if isinstance(diagnostic, dict):
                code = diagnostic.get("code")
                if (
                    diagnostic.get("kind") == "orchmesh.skill-validation-error"
                    and isinstance(code, str)
                    and code in VALIDATION_MESSAGES
                ):
                    raise PlatformToolError(code, VALIDATION_MESSAGES[code])
        raise ValueError("Skill 导入或解析失败，请检查来源、名称和 SKILL.md 格式。")
    return json.loads(output)


async def parse_bundle(settings, directory: Path) -> dict:
    # Official DSH filesystem parser owns frontmatter and invocation semantics.
    with tempfile.TemporaryDirectory(prefix="orchmesh-parse-") as temporary:
        isolated = Path(temporary) / "bundle"
        shutil.copytree(directory, isolated, symlinks=True)
        return await subprocess_json(settings, "skill-probe.mjs", str(isolated))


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


async def snapshot(session, settings, directory: Path) -> SkillRevision:
    files = pack(directory)
    definition = await parse_bundle(settings, directory)
    digest = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    # Concurrent uploads of identical bytes share one immutable bundle.
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    insert = pg_insert if session.bind.dialect.name == "postgresql" else sqlite_insert
    await session.execute(
        insert(SkillRevision)
        .values(
            id=digest,
            files=files,
            definition=definition,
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
        from .builtin_skills import PROTECTED

        raise ValueError(PROTECTED)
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


async def import_source(session, settings, body: SourceImport):
    if body.replace_id:
        target = await session.get(Skill, body.replace_id)
        if target and target.builtin:
            from .builtin_skills import PROTECTED

            raise ValueError(PROTECTED)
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
    if body.name.startswith("-"):
        raise ValueError("无效 Skill 名称")
    with tempfile.TemporaryDirectory(prefix="orchmesh-skills-") as temporary:
        root = Path(temporary)
        await subprocess_json(
            settings, "skill-import.mjs", body.source, body.name, str(root)
        )
        candidates = list((root / ".agents" / "skills").glob("*/SKILL.md"))
        if len(candidates) != 1:
            raise ValueError("请选择来源中的一个明确 Skill")
        return await store(
            session,
            settings,
            candidates[0].parent,
            body.source,
            body.replace_id,
            body.revision,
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


async def task_skills(session, bindings, root: Path) -> list[dict]:
    result = []
    target = root / "skills"
    target.mkdir(parents=True, exist_ok=True)
    for binding in bindings:
        revision = await session.get(SkillRevision, binding["revision"])
        if not revision:
            raise ValueError("任务绑定的 Skill 快照缺失")
        directory = target / revision.definition["name"]
        # Rebuild from immutable bundle, never from the task workspace.
        unpack(revision.files, directory)
        result.append(
            {
                **revision.definition,
                "revision": revision.id,
                "resourceBase": {
                    "kind": "directory",
                    "path": "/skills/" + revision.definition["name"],
                },
            }
        )
    return result


def router(settings, auth, db):
    api = APIRouter(prefix="/api/skills", tags=["skills"])

    def admin(user):
        if not user.is_superuser:
            raise HTTPException(403, "仅管理员可以修改公共 Skill 库")

    @api.get("")
    async def listing(user=Depends(auth.current_user)) -> list[dict]:
        async with db.sessions() as session:
            rows = (await session.scalars(select(Skill).order_by(Skill.name))).all()
            installed = set(
                await session.scalars(
                    select(SkillInstallation.skill_id).where(
                        SkillInstallation.owner_id == user.id
                    )
                )
            )
            return [
                {**export(row), "installed": row.builtin or row.id in installed}
                for row in rows
            ]

    @api.get("/{identifier}")
    async def detail(
        identifier: str, revision: str | None = None, user=Depends(auth.current_user)
    ) -> dict:
        async with db.sessions() as session:
            item = await session.get(Skill, identifier)
            if not item:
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
            return {
                **export(item),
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
            async with db.sessions.begin() as session:
                return await import_source(session, settings, body)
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
        identifier: str, body: SkillState, user=Depends(auth.current_user)
    ) -> dict:
        admin(user)
        async with db.sessions.begin() as session:
            item = await session.get(Skill, identifier, with_for_update=True)
            if not item:
                raise HTTPException(404)
            if item.builtin:
                from .builtin_skills import PROTECTED

                raise HTTPException(409, PROTECTED)
            if item.revision != body.revision:
                raise HTTPException(409, "Skill 已更新")
            item.enabled = body.enabled
            return export(item)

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
                from .builtin_skills import PROTECTED

                raise HTTPException(409, PROTECTED)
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
