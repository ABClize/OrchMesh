"""Owner-scoped authoring and review; publication always uses a frozen bundle."""

import asyncio
import os
import stat
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from ..storage import (
    Conversation,
    Skill,
    SkillDraft,
    SkillRevision,
    SkillSubmission,
    Task,
    ToolReceipt,
    User,
)
from ..workspace import open_path
from .skills import (
    MAX_BYTES,
    extract_upload,
    publish_revision,
    safe_path,
    snapshot,
    unpack,
)


class DraftCreate(BaseModel):
    content: str = Field(min_length=1, max_length=1_000_000)
    request_id: str = Field(min_length=1, max_length=128)


class DraftVersion(BaseModel):
    version: int = Field(ge=1)


class DraftFile(DraftVersion):
    path: str = Field(min_length=1, max_length=4096)
    content: str = Field(max_length=1_000_000)


class SubmissionCreate(DraftVersion):
    request_id: str = Field(min_length=1, max_length=128)


class Review(BaseModel):
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=8000)


async def owned(session, user, identifier, *, admin_read=False):
    item = await session.get(SkillDraft, identifier, with_for_update=True)
    if not item or not (item.owner_id == user.id or (admin_read and user.is_superuser)):
        raise HTTPException(404, "技能草稿不存在")
    return item


def check_version(item, version):
    if item.version != version:
        raise HTTPException(409, "草稿已更新，当前编辑内容已保留。请重新读取后再操作。")


def submission_read(item):
    return {
        key: getattr(item, key)
        for key in (
            "id",
            "draft_id",
            "revision",
            "version",
            "status",
            "reason",
            "created_at",
            "reviewed_at",
            "published_skill_id",
            "base_revision",
        )
    }


async def draft_read(session, item, *, files=False):
    revision = await session.get(SkillRevision, item.revision)
    submissions = list(
        await session.scalars(
            select(SkillSubmission)
            .where(
                SkillSubmission.draft_id == item.id,
            )
            .order_by(SkillSubmission.created_at.desc(), SkillSubmission.id)
        )
    )
    latest = submissions[0] if submissions else None
    result = {
        "id": item.id,
        "owner_id": str(item.owner_id),
        "revision": item.revision,
        "version": item.version,
        "name": revision.definition["name"],
        "description": revision.definition["description"],
        "pending_id": item.pending_id,
        "public_skill_id": item.public_skill_id,
        "source_task_id": item.source_task_id,
        "created_at": item.created_at,
        "status": "pending"
        if item.pending_id
        else (
            latest.status if latest and latest.revision == item.revision else "draft"
        ),
        "submissions": [submission_read(s) for s in submissions],
    }
    if files:
        result.update(files=revision.files, definition=revision.definition)
        result["trials"] = await trials(session, item.id, item.owner_id)
    return result


async def trials(session, draft_id, owner):
    conversations = list(
        await session.scalars(
            select(Conversation).where(
                Conversation.user_id == owner,
                Conversation.skill_trial.is_not(None),
            )
        )
    )
    bindings = {
        c.id: c.skill_trial
        for c in conversations
        if c.skill_trial["draft_id"] == draft_id
    }
    tasks = list(
        await session.scalars(
            select(Task)
            .where(
                Task.owner_id == owner,
                Task.conversation_id.in_(bindings),
                Task.parent_id.is_(None),
            )
            .order_by(Task.created_at.desc())
            .limit(50)
        )
    )
    return [
        {
            "task_id": t.id,
            "conversation_id": t.conversation_id,
            "status": t.status,
            "prompt": t.prompt,
            "output": "\n".join(
                part.get("text", "")
                for message in t.messages
                if message.get("role") == "assistant"
                for part in message.get("content", [])
                if part.get("type") == "text"
            ),
            "revision": bindings[t.conversation_id]["revision"],
            "version": bindings[t.conversation_id]["version"],
        }
        for t in tasks
    ]


async def save_directory(
    session,
    settings,
    owner_id,
    directory,
    *,
    identifier=None,
    version=None,
    source_task_id=None,
):
    item = (
        await session.get(SkillDraft, identifier, with_for_update=True)
        if identifier
        else None
    )
    if identifier:
        if not item or item.owner_id != owner_id:
            raise HTTPException(404, "技能草稿不存在")
        check_version(item, version)
    revision = await snapshot(session, settings, directory)
    if item and item.public_skill_id:
        public = await session.get(Skill, item.public_skill_id)
        if not public or public.author_id != owner_id:
            raise HTTPException(
                409, "原发布技能已删除或归属改变，不能覆盖。请保存为新草稿。"
            )
        if public.name != revision.definition["name"]:
            raise HTTPException(409, "已发布技能不能更名，请保存为新草稿。")
    if item:
        if item.revision != revision.id:
            item.revision = revision.id
            item.version += 1
    else:
        item = SkillDraft(
            id=str(uuid.uuid4()),
            owner_id=owner_id,
            revision=revision.id,
            version=1,
            source_task_id=source_task_id,
        )
        session.add(item)
    await session.flush()
    return item


def copy_workspace_bundle(work: Path, relative: str, target: Path):
    """Pin every path component using the existing no-follow file boundary."""
    total, count = 0, 0
    root_fd = open_path(work, relative, directory=True)

    def copy(directory_fd, destination, depth=0):
        nonlocal total, count
        if depth > 64:
            raise ValueError("技能目录层级过深")
        with os.scandir(directory_fd) as entries:
            for entry in entries:
                safe_path(entry.name)
                count += 1
                if count > 1000:
                    raise ValueError("技能包超过 1000 个文件或目录")
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    fd = os.open(
                        entry.name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=directory_fd,
                    )
                    try:
                        child = destination / entry.name
                        child.mkdir()
                        copy(fd, child, depth + 1)
                    finally:
                        os.close(fd)
                else:
                    fd = os.open(
                        entry.name,
                        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                        dir_fd=directory_fd,
                    )
                    with os.fdopen(fd, "rb") as stream:
                        before = os.fstat(stream.fileno())
                        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                            raise ValueError(
                                "技能包只能包含普通文件，不支持链接或特殊文件"
                            )
                        data = stream.read(MAX_BYTES - total + 1)
                        after = os.fstat(stream.fileno())
                    total += len(data)
                    if total > MAX_BYTES:
                        raise ValueError("技能包超过 25 MiB")
                    if (before.st_size, before.st_mtime_ns) != (
                        after.st_size,
                        after.st_mtime_ns,
                    ):
                        raise ValueError("文件正在写入，请写完后重试保存")
                    (destination / entry.name).write_bytes(data)

    try:
        copy(root_fd, target)
    finally:
        os.close(root_fd)


async def save_from_task(engine, task, args, key):
    async with engine.db.sessions.begin() as session:
        # Receipt + draft commit atomically; a lost tool response never re-reads
        # mutable task files or creates a second draft on retry.
        saved = await session.get(Task, task.id, with_for_update=True)
        receipt = await session.get(ToolReceipt, key)
        if receipt:
            return receipt.result
        conversation = (
            await session.get(Conversation, saved.conversation_id) if saved else None
        )
        if (
            not saved
            or saved.owner_id != task.owner_id
            or not conversation
            or conversation.user_id != saved.owner_id
            or conversation.creator
            or not saved.definition.get("skill_authoring")
            or saved.version_id != "assistant-v1"
            or saved.parent_id
            or saved.agent_id
            or conversation.skill_trial
        ):
            raise ValueError("仅本人默认 OrchMesh 任务可以保存技能草稿")
        if not saved.sandbox:
            raise ValueError("请先申请任务执行环境并在工作目录创建完整技能包")
        path = args["path"]
        if not isinstance(path, str) or not path.startswith("/workspace/"):
            raise ValueError("只能保存当前任务 /workspace/ 下的技能目录")
        relative = path[len("/workspace/") :]
        safe_path(relative)
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                await asyncio.to_thread(
                    copy_workspace_bundle,
                    engine.sandboxes.root(saved.id) / "work",
                    relative,
                    root,
                )
                item = await save_directory(
                    session,
                    engine.settings,
                    saved.owner_id,
                    root,
                    identifier=args.get("id"),
                    version=args.get("version"),
                    source_task_id=saved.id,
                )
                result = {
                    "kind": "orchmesh.skill-draft",
                    "draft_id": item.id,
                    "version": item.version,
                    "revision": item.revision,
                    "status": "draft",
                    "name": (
                        await session.get(SkillRevision, item.revision)
                    ).definition["name"],
                }
                session.add(ToolReceipt(id=key, task_id=saved.id, result=result))
                return result
        except (OSError, HTTPException) as error:
            raise ValueError(
                "技能包不可访问或草稿版本冲突，请检查文件和本人草稿版本"
            ) from error


def router(settings, auth, db):
    api = APIRouter(prefix="/api/skill-authoring", tags=["skill-authoring"])

    @api.get("/drafts")
    async def listing(user: Annotated[User, Depends(auth.current_user)]) -> list[dict]:
        async with db.sessions() as session:
            rows = await session.scalars(
                select(SkillDraft)
                .where(
                    SkillDraft.owner_id == user.id,
                )
                .order_by(SkillDraft.created_at.desc(), SkillDraft.id)
            )
            return [await draft_read(session, row) for row in rows]

    @api.post("/drafts")
    async def create(
        body: DraftCreate, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        identifier = str(uuid.uuid5(user.id, "skill-draft:" + body.request_id))
        async with db.sessions.begin() as session:
            # Same-owner create serialization also handles simultaneous request retries.
            await session.get(User, user.id, with_for_update=True)
            existing = await session.get(SkillDraft, identifier)
            if existing:
                return await draft_read(session, existing, files=True)
            try:
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    (root / "SKILL.md").write_text(body.content)
                    item = await save_directory(session, settings, user.id, root)
                    item.id = identifier
                    await session.flush()
                    return await draft_read(session, item, files=True)
            except ValueError as error:
                raise HTTPException(422, str(error)) from None

    @api.post("/upload")
    async def upload(
        file: UploadFile,
        user: Annotated[User, Depends(auth.current_user)],
        id: str | None = None,
        version: int | None = None,
    ) -> dict:
        data = await file.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(413, "上传限 10 MiB")
        try:
            with tempfile.TemporaryDirectory() as temporary:
                directory = extract_upload(data, file.filename or "", Path(temporary))
                async with db.sessions.begin() as session:
                    item = await save_directory(
                        session,
                        settings,
                        user.id,
                        directory,
                        identifier=id,
                        version=version,
                    )
                    return await draft_read(session, item, files=True)
        except (ValueError, zipfile.BadZipFile) as error:
            raise HTTPException(422, str(error)) from None

    @api.get("/drafts/{identifier}")
    async def detail(
        identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions() as session:
            return await draft_read(
                session,
                await owned(session, user, identifier, admin_read=True),
                files=True,
            )

    @api.put("/drafts/{identifier}/file")
    async def edit(
        identifier: str,
        body: DraftFile,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        try:
            async with db.sessions.begin() as session:
                item = await owned(session, user, identifier)
                check_version(item, body.version)
                revision = await session.get(SkillRevision, item.revision)
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    unpack(revision.files, root)
                    target = root / safe_path(body.path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(body.content)
                    item = await save_directory(
                        session,
                        settings,
                        user.id,
                        root,
                        identifier=identifier,
                        version=body.version,
                    )
                    return await draft_read(session, item, files=True)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.delete("/drafts/{identifier}/file")
    async def delete_file(
        identifier: str,
        path: str,
        version: int,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        try:
            async with db.sessions.begin() as session:
                item = await owned(session, user, identifier)
                check_version(item, version)
                if safe_path(path) == "SKILL.md":
                    raise ValueError("不能删除 SKILL.md")
                revision = await session.get(SkillRevision, item.revision)
                if path not in revision.files:
                    raise HTTPException(404, "文件不存在")
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    unpack(revision.files, root)
                    (root / path).unlink()
                    item = await save_directory(
                        session,
                        settings,
                        user.id,
                        root,
                        identifier=identifier,
                        version=version,
                    )
                    return await draft_read(session, item, files=True)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.post("/drafts/{identifier}/submit")
    async def submit(
        identifier: str,
        body: SubmissionCreate,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            item = await owned(session, user, identifier)
            existing = await session.scalar(
                select(SkillSubmission).where(
                    SkillSubmission.draft_id == identifier,
                    SkillSubmission.request_id == body.request_id,
                )
            )
            if existing:
                if existing.version != body.version:
                    raise HTTPException(409, "提交请求标识已用于另一版本")
                return submission_read(existing)
            check_version(item, body.version)
            if item.pending_id:
                pending = await session.get(SkillSubmission, item.pending_id)
                if pending.version == item.version:
                    return submission_read(pending)
                raise HTTPException(409, "已有版本正在审核，请先撤回或等待审核结果")
            public = (
                await session.get(Skill, item.public_skill_id, with_for_update=True)
                if item.public_skill_id
                else None
            )
            if item.public_skill_id and (not public or public.author_id != user.id):
                raise HTTPException(409, "原发布技能已删除或归属改变，请保存为新草稿")
            if public and public.revision == item.revision:
                raise HTTPException(409, "这个文件版本已发布，无需重复提交")
            value = SkillSubmission(
                id=str(uuid.uuid4()),
                draft_id=item.id,
                owner_id=user.id,
                request_id=body.request_id,
                revision=item.revision,
                version=item.version,
                public_skill_id=public.id if public else None,
                base_revision=public.revision if public else None,
                status="pending",
                reason="",
            )
            session.add(value)
            item.pending_id = value.id
            await session.flush()
            return submission_read(value)

    @api.post("/submissions/{identifier}/withdraw")
    async def withdraw(
        identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions.begin() as session:
            submission = await session.get(SkillSubmission, identifier)
            if not submission or submission.owner_id != user.id:
                raise HTTPException(404, "提交不存在")
            item = await owned(session, user, submission.draft_id)
            submission = await session.get(
                SkillSubmission,
                identifier,
                with_for_update=True,
                populate_existing=True,
            )
            if submission.status == "withdrawn":
                return submission_read(submission)
            if submission.status != "pending":
                raise HTTPException(409, "此版本已审核，不能撤回")
            submission.status = "withdrawn"
            submission.reviewed_at = datetime.now(UTC).isoformat()
            item.pending_id = None
            return submission_read(submission)

    @api.post("/drafts/{identifier}/trial")
    async def trial(
        identifier: str,
        body: SubmissionCreate,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            item = await owned(session, user, identifier)
            cid = str(
                uuid.uuid5(user.id, f"skill-trial:{identifier}:{body.request_id}")
            )
            existing = await session.get(Conversation, cid)
            if existing:
                if existing.skill_trial["version"] != body.version:
                    raise HTTPException(409, "试用请求标识已用于另一版本")
                return {"conversation_id": cid}
            check_version(item, body.version)
            revision = await session.get(SkillRevision, item.revision)
            session.add(
                Conversation(
                    id=cid,
                    user_id=user.id,
                    title=f"技能试用 · {revision.definition['name']} · v{item.version}",
                    skill_trial={
                        "draft_id": item.id,
                        "revision": item.revision,
                        "version": item.version,
                    },
                )
            )
            return {"conversation_id": cid}

    def administrator(user):
        if not user.is_superuser:
            raise HTTPException(403, "仅管理员可以审核技能")

    @api.get("/submissions")
    async def queue(user: Annotated[User, Depends(auth.current_user)]) -> list[dict]:
        administrator(user)
        async with db.sessions() as session:
            rows = await session.scalars(
                select(SkillSubmission)
                .where(
                    SkillSubmission.status == "pending",
                )
                .order_by(SkillSubmission.created_at, SkillSubmission.id)
            )
            result = []
            for row in rows:
                revision = await session.get(SkillRevision, row.revision)
                author = await session.get(User, row.owner_id)
                result.append(
                    {
                        **submission_read(row),
                        "name": revision.definition["name"],
                        "description": revision.definition["description"],
                        "author": author.email if author else str(row.owner_id),
                    }
                )
            return result

    @api.get("/submissions/{identifier}")
    async def submission_detail(
        identifier: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with db.sessions() as session:
            value = await session.get(SkillSubmission, identifier)
            if not value or not (value.owner_id == user.id or user.is_superuser):
                raise HTTPException(404, "提交不存在")
            revision = await session.get(SkillRevision, value.revision)
            base = (
                await session.get(SkillRevision, value.base_revision)
                if value.base_revision
                else None
            )
            author = await session.get(User, value.owner_id)
            return {
                **submission_read(value),
                "name": revision.definition["name"],
                "author": author.email if author else str(value.owner_id),
                "files": revision.files,
                "definition": revision.definition,
                "base_files": base.files if base else {},
                "trials": await trials(session, value.draft_id, value.owner_id),
            }

    @api.post("/submissions/{identifier}/review")
    async def review(
        identifier: str, body: Review, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        administrator(user)
        reason = body.reason.strip()
        if body.decision == "reject" and not reason:
            raise HTTPException(422, "退回修改必须填写原因")
        try:
            async with db.sessions.begin() as session:
                value = await session.get(SkillSubmission, identifier)
                if not value:
                    raise HTTPException(404, "提交不存在")
                # All transitions lock draft then submission, including withdrawal.
                item = await session.get(
                    SkillDraft, value.draft_id, with_for_update=True
                )
                value = await session.get(
                    SkillSubmission,
                    identifier,
                    with_for_update=True,
                    populate_existing=True,
                )
                status = "approved" if body.decision == "approve" else "rejected"
                if value.status != "pending":
                    if value.status == status and value.reason == reason:
                        return submission_read(value)
                    raise HTTPException(409, "此提交已处理，请重新读取审核结果")
                if not item or item.pending_id != value.id:
                    raise HTTPException(409, "待审核记录已改变")
                if status == "approved":
                    revision = await session.get(SkillRevision, value.revision)
                    name = revision.definition["name"]
                    if session.bind.dialect.name == "postgresql":
                        # Serialize name admission even when no catalog row exists.
                        await session.execute(
                            text(
                                "SELECT pg_advisory_xact_lock("
                                "hashtextextended(:name, 0))"
                            ),
                            {"name": "skill:" + name},
                        )
                    public = (
                        await session.get(
                            Skill,
                            value.public_skill_id,
                            with_for_update=True,
                            populate_existing=True,
                        )
                        if value.public_skill_id
                        else None
                    )
                    conflict = await session.scalar(
                        select(Skill).where(Skill.name == name).with_for_update()
                    )
                    if value.public_skill_id:
                        if (
                            not public
                            or public.author_id != value.owner_id
                            or public.revision != value.base_revision
                            or public.name != name
                        ):
                            raise HTTPException(
                                409, "公开版本或作者已改变，请退回并让作者重新提交"
                            )
                    elif conflict:
                        raise HTTPException(
                            409, "同名技能已存在，不能覆盖其他技能。请退回修改。"
                        )
                    else:
                        public = Skill(
                            id=str(uuid.uuid4()),
                            name=name,
                            enabled=True,
                            author_id=value.owner_id,
                            source="reviewed",
                        )
                        session.add(public)
                    public.revision = value.revision
                    public.description = revision.definition["description"]
                    await session.flush()
                    await publish_revision(session, public.id, value.revision)
                    item.public_skill_id = public.id
                    value.published_skill_id = public.id
                value.status, value.reason = status, reason
                value.reviewer_id, value.reviewed_at = (
                    user.id,
                    datetime.now(UTC).isoformat(),
                )
                item.pending_id = None
                return submission_read(value)
        except IntegrityError:
            raise HTTPException(409, "技能发布发生冲突，请刷新后重新审核") from None

    return api
