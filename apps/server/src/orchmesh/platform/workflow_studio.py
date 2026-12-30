"""Private drafts and immutable, tested workflow releases."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from ..storage import (
    Conversation,
    Task,
    User,
    WorkflowDraft,
    WorkflowMcpAccess,
    WorkflowVersion,
    now_utc,
    utc,
)
from . import workflow_resources, workflow_subflows, workflow_tools
from .admission import admission_session, conversation_model
from .operations import identity
from .publication import active_agent
from .revocation import stop_affected
from .workflow_catalog import (
    CURRENT_FORMAT,
    Release,
    current_version,
    enqueue_workflow,
    read_release,
)
from .workflow_dependencies import resolve
from .workflow_graph import Scope, WorkflowGraph, WorkflowTool, compile_graph


class DraftSummary(BaseModel):
    id: str
    name: str
    description: str
    revision: int
    candidate_id: str
    current_version: str | None
    archived: bool
    updated_at: datetime


class DraftDocument(DraftSummary):
    graph: WorkflowGraph


class Revision(BaseModel, extra="forbid"):
    revision: int = Field(gt=0, strict=True)


class DraftUpdate(Revision):
    graph: WorkflowGraph
    reset: bool = False


def executable(graph: WorkflowGraph):
    return {
        "name": graph.name,
        "description": graph.description,
        "nodes": [
            n.model_dump(exclude={"x", "y", "collapsed"})
            for n in graph.nodes
            if n.operation != "note"
        ],
    }


async def owned(session, owner, key, revision=None):
    q = select(WorkflowDraft).where(
        WorkflowDraft.id == key, WorkflowDraft.owner_id == owner
    )
    if revision is not None:
        q = q.with_for_update().execution_options(populate_existing=True)
    row = await session.scalar(q)
    if not row:
        raise HTTPException(404, "工作流不存在。")
    if revision is not None and revision != row.revision:
        raise HTTPException(
            409, "另一窗口已修改草稿。请先导出本地副本，再打开最新版本。"
        )
    return row


def summary(row: WorkflowDraft, live: str | None):
    return DraftSummary(
        id=row.id,
        revision=row.revision,
        candidate_id=row.candidate_id,
        name=row.graph["name"],
        description=row.graph["description"],
        archived=row.archived,
        updated_at=utc(row.updated_at),
        current_version=live,
    )


async def current(session, row):
    return await current_version(session, row.owner_id, row.id)


def inactive_document(row: WorkflowDraft) -> DraftDocument | DraftSummary:
    """Retiring or restoring a draft must work even after a node type is removed."""
    state = summary(row, None)
    try:
        graph = WorkflowGraph.model_validate(row.graph)
    except ValidationError:
        return state
    return DraftDocument(**state.model_dump(), graph=graph)


def stored_graph(raw):
    try:
        return WorkflowGraph.model_validate(raw)
    except ValidationError as exc:
        raise HTTPException(
            409, "当前版本无法打开这个工作流，请用现有组件重新创建。"
        ) from exc


async def document(session, row):
    live = await current(session, row)
    return DraftDocument(
        **summary(row, live.id if live else None).model_dump(),
        graph=stored_graph(row.graph),
    )


class WorkflowTrialRequest(Revision):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")
    scope: Scope = "whole"
    target: str | None = Field(default=None, max_length=40)
    inputs: dict[
        str,
        Annotated[str, Field(strict=True)]
        | Annotated[int, Field(strict=True)]
        | Annotated[bool, Field(strict=True)],
    ] = Field(max_length=32)


class WorkflowTrial(BaseModel):
    current_format: bool
    id: str
    candidate_id: str
    conversation_id: str
    scope: Scope
    target: str | None
    inputs: dict
    status: str
    created_at: datetime
    result: str | None


class Publish(Revision):
    proof_id: str = Field(max_length=64)


class WorkflowSnapshot(BaseModel):
    id: str
    graph: WorkflowGraph
    current: bool
    created_at: datetime
    proof_id: str | None


def trials(owner, key):
    return (
        select(Task)
        .join(Conversation, Conversation.id == Task.conversation_id)
        .where(
            Conversation.user_id == owner,
            Conversation.workflow_draft_id == key,
            Task.owner_id == owner,
            Task.foreground,
            Task.workflow_version_id.is_not(None),
        )
    )


def current_format(task: Task) -> bool:
    return (
        task.inputs.execution_spec["workflow"].get("format_version") == CURRENT_FORMAT
    )


def trial_info(task: Task):
    body = task.inputs.request_body["trial_request"]
    outcome = task.resolution or {}
    return WorkflowTrial(
        current_format=current_format(task),
        id=task.id,
        candidate_id=task.workflow_version_id or "",
        conversation_id=task.conversation_id,
        scope=body["scope"],
        target=body.get("target"),
        inputs=body["inputs"],
        status=task.status,
        created_at=utc(task.created_at),
        result=outcome.get("summary") or outcome.get("error"),
    )


def versions(owner, key):
    return select(WorkflowVersion).where(
        WorkflowVersion.owner_id == owner, WorkflowVersion.workflow_id == key
    )


async def check_bindings(session, owner, release: Release):
    grants = {}
    previous = None
    for node in release.nodes:
        if not (binding := node.binding):
            continue
        # A private, never-published agent candidate cannot be guessed by ID.
        agent = await active_agent(session, binding.agent_id)
        if agent.published_version != binding.version_id:
            if previous is None:
                previous = {
                    (b["agent_id"], b["version_id"])
                    for doc in await session.scalars(
                        versions(owner, release.workflow_id).with_only_columns(
                            WorkflowVersion.definition
                        )
                    )
                    for item in doc["nodes"]
                    if (b := item.get("binding"))
                }
            if (binding.agent_id, binding.version_id) not in previous:
                raise HTTPException(
                    409, f"{node.name}绑定的版本不可用，请选择已发布版本。"
                )
        try:
            _, _, grants[node.id] = await resolve(
                session, owner, binding.model_dump(), admitted=False
            )
        except (HTTPException, ValueError):
            raise HTTPException(
                409, f"{node.name}的版本、技能或 MCP 授权不可用，请重新检查。"
            ) from None
    return grants


async def start_trial(manager, session, owner, key, body: WorkflowTrialRequest):
    await session.get(User, owner, with_for_update=True)
    await owned(session, owner, key)
    old = await session.scalar(
        select(Task).where(
            Task.owner_id == owner,
            Task.parent_id.is_(None),
            Task.request_key == body.request_id,
        )
    )
    if old:
        if (
            old.workflow_id != key
            or not old.trial
            or identity(old.inputs.request_body.get("trial_request"))
            != identity(body.model_dump(mode="json"))
        ):
            raise HTTPException(409, "请求编号已用于不同的试跑。")
        return trial_info(old)
    row = await owned(session, owner, key, body.revision)
    if row.archived:
        raise HTTPException(409, "请先恢复工作流。")
    try:
        release = compile_graph(
            stored_graph(row.graph),
            key,
            row.candidate_id,
            scope=body.scope,
            target=body.target,
        )
        inputs = release.input_type.model_validate(body.inputs).model_dump()
    except ValidationError as exc:
        errors = exc.errors(include_input=False)
        fields = "、".join(str(err["loc"][0]) for err in errors if err["loc"])
        raise HTTPException(
            422, "试跑输入缺失、类型或范围有误。请核对 " + fields
        ) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    grants = await check_bindings(session, owner, release)
    children = await workflow_subflows.snapshot(session, owner, release)
    chat = Conversation(
        id=str(uuid.uuid4()),
        user_id=owner,
        workflow_draft_id=key,
        trial_revision=row.revision,
        title="工作流试跑 · " + release.name,
        memory_enabled=False,
        reasoning="default",
    )
    session.add(chat)
    try:
        model = (
            conversation_model(manager.settings, chat)
            if grants or workflow_subflows.needs_model(children)
            else {}
        )
    except ValueError as exc:
        raise HTTPException(422, "请先配置可用的模型。") from exc
    task = await enqueue_workflow(
        session,
        manager,
        release,
        grants,
        owner=owner,
        conversation_id=chat.id,
        model=model,
        children=children,
        limit=manager.settings.max_tasks_per_root,
        request_id=body.request_id,
        body={
            "workflow_id": key,
            "version_id": row.candidate_id,
            "inputs": inputs,
            "trial_request": body.model_dump(mode="json"),
        },
    )
    return trial_info(task)


def router(auth, manager):
    api = APIRouter(prefix="/api/workflows/drafts", tags=["workflows"])
    db = manager.db

    @api.get("")
    async def drafts(
        user: Annotated[User, Depends(auth.current_user)],
    ) -> list[DraftSummary]:
        async with db.sessions() as session:
            records = await session.execute(
                select(WorkflowDraft, WorkflowVersion.id)
                .outerjoin(
                    WorkflowVersion,
                    (WorkflowVersion.owner_id == user.id)
                    & (WorkflowVersion.workflow_id == WorkflowDraft.id)
                    & WorkflowVersion.current.is_(True),
                )
                .where(WorkflowDraft.owner_id == user.id)
                .order_by(WorkflowDraft.updated_at.desc())
            )
            return [summary(row, live) for row, live in records]

    @api.post("", status_code=201)
    async def create(
        graph: WorkflowGraph, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument:
        async with db.sessions.begin() as session:
            row = WorkflowDraft(
                id=str(uuid.uuid4()),
                owner_id=user.id,
                revision=1,
                candidate_id=str(uuid.uuid4()),
                graph=graph.model_dump(mode="json"),
            )
            session.add(row)
            await session.flush()
            return await document(session, row)

    @api.get("/tools")
    async def tools(
        user: Annotated[User, Depends(auth.current_user)],
    ) -> list[WorkflowTool]:
        async with db.sessions() as session:
            return [
                item[0]
                for item in (await workflow_tools.catalog(session, user.id)).values()
            ]

    @api.get("/{key}/resources")
    async def visible_resources(
        key: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> workflow_resources.WorkflowResources:
        async with db.sessions() as session:
            return await workflow_resources.resources(
                session, await owned(session, user.id, key)
            )

    @api.get("/{key}/access")
    async def access(
        key: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[workflow_tools.WorkflowAccess]:
        async with db.sessions() as session:
            await owned(session, user.id, key)
            rows = await session.scalars(
                select(WorkflowMcpAccess).where(
                    WorkflowMcpAccess.owner_id == user.id,
                    WorkflowMcpAccess.workflow_id == key,
                )
            )
            return [workflow_tools.WorkflowAccess.model_validate(row) for row in rows]

    @api.post("/{key}/access")
    async def consent(
        key: str,
        body: workflow_tools.WorkflowConsent,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> workflow_tools.WorkflowAccess:
        async with db.sessions.begin() as session:
            row = await owned(session, user.id, key, body.revision)
            if row.archived:
                raise HTTPException(409, "请先恢复工作流。")
            if row.candidate_id == body.version_id:
                graph = row.graph
            else:
                live = await current(session, row)
                if not live or live.id != body.version_id:
                    raise HTTPException(409, "版本已变化，请重新核对。")
                graph = live.definition["graph"]
            value = await workflow_tools.grant(
                session, user.id, key, stored_graph(graph), body
            )
            return workflow_tools.WorkflowAccess.model_validate(value)

    @api.delete("/{key}/access/{grant_id}")
    async def revoke(
        key: str,
        grant_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        emergency: bool = False,
    ) -> dict:
        async with db.sessions.begin() as session:
            await owned(session, user.id, key)
            entry = await session.scalar(
                select(WorkflowMcpAccess)
                .where(
                    WorkflowMcpAccess.owner_id == user.id,
                    WorkflowMcpAccess.workflow_id == key,
                    WorkflowMcpAccess.grant_id == grant_id,
                )
                .with_for_update()
            )
            if not entry:
                raise HTTPException(404, "授权不存在或已撤销。")
            await session.delete(entry)
            count = 0
            if emergency:
                count = await stop_affected(
                    session,
                    manager,
                    lambda task: any(
                        spec.get("workflow_mcp_id") == grant_id
                        for spec in task.workflow_specs
                    ),
                    owner=user.id,
                )
            return {"stopping": count}

    @api.get("/{key}")
    async def read(
        key: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument:
        async with db.sessions() as session:
            return await document(session, await owned(session, user.id, key))

    @api.put("/{key}")
    async def save(
        key: str, body: DraftUpdate, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument:
        async with db.sessions.begin() as session:
            row = await owned(session, user.id, key, body.revision)
            if row.archived:
                raise HTTPException(409, "请先恢复已归档的工作流。")
            if body.reset or executable(body.graph) != executable(
                stored_graph(row.graph)
            ):
                row.candidate_id = str(uuid.uuid4())
            row.graph = body.graph.model_dump(mode="json")
            row.revision += 1
            row.updated_at = now_utc()
            return await document(session, row)

    @api.post("/{key}/trials", status_code=202)
    async def run(
        key: str,
        body: WorkflowTrialRequest,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> WorkflowTrial:
        async with admission_session(manager) as session:
            return await start_trial(manager, session, user.id, key, body)

    @api.get("/{key}/trials")
    async def runs(
        key: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[WorkflowTrial]:
        async with db.sessions() as session:
            await owned(session, user.id, key)
            rows = await session.scalars(
                trials(user.id, key).order_by(Task.created_at.desc()).limit(50)
            )
            return [trial_info(task) for task in rows]

    @api.get("/{key}/versions")
    async def history(
        key: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[WorkflowSnapshot]:
        async with db.sessions() as session:
            await owned(session, user.id, key)
            rows = await session.scalars(
                versions(user.id, key).order_by(WorkflowVersion.created_at.desc())
            )
            return [
                WorkflowSnapshot(
                    id=r.id,
                    graph=release.graph,
                    current=r.current,
                    created_at=utc(r.created_at),
                    proof_id=r.proof_id,
                )
                for r in rows
                if (release := read_release(r))
            ]

    @api.post("/{key}/publish")
    async def publish(
        key: str, body: Publish, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument:
        async with db.sessions.begin() as session:
            row = await owned(session, user.id, key, body.revision)
            task = await session.scalar(
                trials(user.id, key).where(
                    Task.id == body.proof_id,
                    Task.outcome == "succeeded",
                    Task.workflow_version_id == row.candidate_id,
                )
            )
            if row.archived or not task or not task.trial:
                raise HTTPException(409, "请选择当前草稿成功的整图试跑。")
            if not current_format(task):
                raise HTTPException(
                    409, "试跑记录来自旧版，请重新试跑整个工作流后再发布。"
                )
            release = Release.model_validate(task.inputs.execution_spec["workflow"])
            graph = stored_graph(row.graph)
            if (
                release.scope != "whole"
                or release.workflow_id != key
                or release.version_id != row.candidate_id
                or executable(release.graph) != executable(graph)
            ):
                raise HTTPException(409, "仅当前候选版本的整图试跑可用于发布。")
            if await session.get(WorkflowVersion, row.candidate_id):
                raise HTTPException(409, "该候选版本已发布。")
            direct = await workflow_tools.snapshot(session, user.id, release)
            if any(task.inputs.execution_spec.get(k) != v for k, v in direct.items()):
                raise HTTPException(409, "MCP 工具授权已变化，请重新试跑。")
            children = await workflow_subflows.snapshot(session, user.id, release)
            if children != task.inputs.execution_spec.get("subflows", {}):
                raise HTTPException(409, "子流程依赖或授权已变化，请重新试跑。")
            if await check_bindings(session, user.id, release) != task.workflow_grants:
                raise HTTPException(409, "助手授权已变化，请重新试跑。")
            live = await current_version(session, user.id, key, write=True)
            if live:
                live.current = False
                await session.flush()
            session.add(
                WorkflowVersion(
                    id=row.candidate_id,
                    workflow_id=key,
                    owner_id=user.id,
                    current=True,
                    definition=release.model_copy(update={"graph": graph}).model_dump(
                        mode="json"
                    ),
                    proof_id=task.id,
                )
            )
            row.revision += 1
            row.updated_at = now_utc()
            await session.flush()
            return await document(session, row)

    @api.post("/{key}/unpublish")
    async def unpublish(
        key: str, body: Revision, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument | DraftSummary:
        async with db.sessions.begin() as session:
            row = await owned(session, user.id, key, body.revision)
            live = await current_version(session, user.id, key, write=True)
            if not live:
                raise HTTPException(409, "工作流已下架。")
            live.current = False
            if row.candidate_id == live.id:
                row.candidate_id = str(uuid.uuid4())
            row.revision += 1
            row.updated_at = now_utc()
            await session.flush()
            return inactive_document(row)

    @api.post("/{key}/archive")
    async def archive(
        key: str, body: Revision, user: Annotated[User, Depends(auth.current_user)]
    ) -> DraftDocument | DraftSummary:
        async with db.sessions.begin() as session:
            row = await owned(session, user.id, key, body.revision)
            if await current(session, row):
                raise HTTPException(409, "请先下架工作流。")
            row.archived = not row.archived
            row.revision += 1
            row.updated_at = now_utc()
            return inactive_document(row)

    return api
