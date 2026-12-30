"""Published business workflows. Only server-defined operations can run."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    AgentMcpAccess,
    AgentVersion,
    Task,
    TaskInput,
    User,
    WorkflowVersion,
)
from . import workflow_subflows, workflow_tools
from .admission import ExecutionSpec
from .tool_errors import PlatformToolError, validate_tool_arguments
from .workflow_dependencies import resolve
from .workflow_graph import Binding, Operation, Scope, WorkflowGraph, input_schema


class Node(BaseModel, extra="forbid", frozen=True):
    id: str
    name: str
    operation: Operation
    binding: Binding | None = None
    when: tuple[str, bool] | None = None
    needs: tuple[str, ...] = ()


CURRENT_FORMAT = 2


class Release(BaseModel, extra="forbid", frozen=True):
    workflow_id: str
    version_id: str
    name: str
    description: str
    nodes: tuple[Node, ...]
    format_version: Literal[1, 2] = CURRENT_FORMAT
    graph: WorkflowGraph
    scope: Scope = "whole"
    target: str = "output"

    @property
    def input_type(self):
        return input_schema(
            self.graph, self.scope, self.target, {node.id for node in self.nodes}
        )

    def catalog_entry(self) -> dict:
        return {
            **self.model_dump(
                include={"workflow_id", "version_id", "name", "description"}
            ),
            "inputs": self.input_type.model_json_schema(),
            "outputs": list(self.graph.get(self.target).fields),
        }


def read_release(row: WorkflowVersion) -> Release | None:
    """Unsupported definitions cannot run or block the rest of the catalog."""
    try:
        return Release.model_validate(row.definition)
    except ValidationError:
        return None


async def current_version(session, owner, workflow_id, *, write=False):
    return await session.scalar(
        select(WorkflowVersion)
        .where(
            WorkflowVersion.owner_id == owner,
            WorkflowVersion.workflow_id == workflow_id,
            WorkflowVersion.current.is_(True),
        )
        .with_for_update(read=not write)
    )


async def published(session, owner):
    rows = await session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.owner_id == owner, WorkflowVersion.current.is_(True))
        .order_by(WorkflowVersion.created_at, WorkflowVersion.id)
    )
    return [item for row in rows if (item := read_release(row))]


async def callable_releases(session, owner):
    releases: list[Release] = []
    for release in await published(session, owner):
        if (await workflow_info(session, owner, release)).available:
            releases.append(release)
    return releases


async def discover(session, owner, query: str, limit: int, offset: int) -> dict:
    needle = query.strip().casefold()
    matches = [
        r
        for r in await callable_releases(session, owner)
        if needle in f"{r.workflow_id} {r.name} {r.description}".casefold()
    ]
    end = offset + limit
    page = matches[offset:end]
    return {
        "total": len(matches),
        "workflows": [r.catalog_entry() for r in page],
        "next_offset": end if len(matches) > end else None,
    }


class WorkflowRequest(BaseModel, extra="forbid", frozen=True):
    workflow_id: str = Field(min_length=1, max_length=64)
    version_id: str = Field(min_length=1, max_length=64)
    inputs: dict
    input_ids: list[str] = Field(default_factory=list)


async def admit(
    session: AsyncSession,
    service,
    actor: Task,
    request: WorkflowRequest,
    title: str | None,
) -> Task:
    """Called under the chat and actor locks, inside the dispatch receipt."""
    user = await session.get(User, actor.owner_id)
    if not user or not user.is_active:
        raise PlatformToolError("ACCOUNT_UNAVAILABLE", "账号不可用。")
    row = await current_version(session, actor.owner_id, request.workflow_id)
    release = read_release(row) if row and row.id == request.version_id else None
    if not release or (release.workflow_id, release.version_id) != (
        request.workflow_id,
        request.version_id,
    ):
        raise PlatformToolError(
            "WORKFLOW_UNAVAILABLE", "流程或版本不可用，请重新查询工作流。"
        )
    if request.input_ids:
        raise PlatformToolError("INVALID_INPUT", "此流程只接收声明的字段，不接收文件。")
    validate_tool_arguments(release.input_type, request.inputs)
    grants = {}
    for node in release.nodes:
        if not node.binding:
            continue
        try:
            _, _, grants[node.id] = await resolve(
                session, actor.owner_id, node.binding.model_dump(), admitted=False
            )
        except (HTTPException, ValueError):
            raise PlatformToolError(
                "DEPENDENCY_UNAVAILABLE",
                f"{node.name}所需的智能体、技能或个人 MCP 授权不可用，请核对原版本。",
            ) from None
    try:
        children = await workflow_subflows.snapshot(session, actor.owner_id, release)
    except HTTPException as exc:
        raise PlatformToolError("DEPENDENCY_UNAVAILABLE", exc.detail) from None
    return await enqueue_workflow(
        session,
        service,
        release,
        grants,
        owner=actor.owner_id,
        conversation_id=actor.conversation_id,
        model=actor.model if grants or workflow_subflows.needs_model(children) else {},
        children=children,
        limit=actor.inputs.execution_spec["max_tasks_per_root"],
        background_for=actor.id,
        body={**request.model_dump(), "background_title": title or release.name},
    )


async def enqueue_workflow(
    session,
    service,
    release,
    grants,
    *,
    owner,
    conversation_id,
    model,
    limit,
    body,
    background_for=None,
    request_id=None,
    children=None,
    parent: Task | None = None,
) -> Task:
    tid = str(uuid.uuid4())
    settings = service.settings
    direct = await workflow_tools.snapshot(session, owner, release)
    spec = ExecutionSpec(
        trial=background_for is None and parent is None,
        agent_id=None,
        agent_name=release.name,
        definition={"name": release.name, "tools": []},
        model=model,
        platform_prompt="",
        run_timeout=settings.run_timeout,
        max_tasks_per_root=limit,
        task_request_limit=settings.task_request_limit,
        search=None,
        grants=[],
        mcps=[],
        checkpoint=None,
        source_session=None,
    )
    task = Task(
        id=tid,
        owner_id=owner,
        conversation_id=conversation_id,
        root_id=parent.root_id if parent else tid,
        parent_id=parent.id if parent else None,
        request_key=request_id or tid,
        background_for=background_for,
        workflow_version_id=release.version_id,
        inputs=TaskInput(
            session_key=tid,
            request_body={
                **body,
                "prompt": release.name,
            },
            execution_spec={
                **spec.model_dump(),
                "workflow": release.model_dump(mode="json"),
                "workflow_grants": grants,
                "subflows": children or {},
                **direct,
            },
        ),
    )
    session.add(task)
    await service.enqueue(session, "execute_task", tid, tid)
    return task


class WorkflowBinding(Binding, frozen=True):
    node_id: str
    name: str
    needs_consent: bool
    available: bool


class PreviousAccess(Binding, frozen=True):
    name: str
    grant_id: str


class WorkflowInfo(BaseModel):
    workflow_id: str
    version_id: str
    name: str
    description: str
    bindings: list[WorkflowBinding]
    available: bool
    tool_error: str | None = None
    previous_access: list[PreviousAccess] = Field(default_factory=list)


async def workflow_info(
    session, owner, release: Release, *, exclude: str | None = None
) -> WorkflowInfo:
    bindings = []
    for node in release.nodes:
        if not (binding := node.binding):
            continue
        agent = await session.get(AgentDefinition, binding.agent_id)
        version = await session.get(AgentVersion, binding.version_id)
        visible = bool(
            agent
            and not agent.archived
            and agent.published_version
            and version
            and version.agent_id == binding.agent_id
            and not version.disabled
        )
        try:
            await resolve(session, owner, binding.model_dump(), admitted=False)
            ready = True
        except (HTTPException, ValueError):
            ready = False
        bindings.append(
            WorkflowBinding(
                **binding.model_dump(),
                node_id=node.id,
                available=ready,
                name=version.definition["name"]
                if visible and version
                else "智能体不可用",
                needs_consent=bool(
                    visible
                    and agent
                    and agent.owner_id != owner
                    and version
                    and version.definition.get("mcps")
                ),
            )
        )
    try:
        await workflow_tools.snapshot(session, owner, release)
        await workflow_subflows.snapshot(session, owner, release, exclude=exclude)
        tool_error = None
    except HTTPException as exc:
        tool_error = exc.detail
    return WorkflowInfo(
        **release.catalog_entry(),
        bindings=bindings,
        available=not tool_error and all(b.available for b in bindings),
        tool_error=tool_error,
    )


async def previous_access(session, owner, flow: WorkflowInfo) -> list[PreviousAccess]:
    """Old orders can still be running after a rebind. Offer revocation only."""
    editable = {(b.agent_id, b.version_id) for b in flow.bindings if b.needs_consent}
    candidates = {
        (grant.agent_id, grant.version_id): PreviousAccess(
            agent_id=grant.agent_id,
            version_id=grant.version_id,
            grant_id=grant.grant_id,
            name=name,
        )
        for grant, name in await session.execute(
            select(AgentMcpAccess, AgentVersion.definition["name"].as_string())
            .join(AgentVersion, AgentMcpAccess.version_id == AgentVersion.id)
            .where(
                AgentMcpAccess.owner_id == owner,
                AgentVersion.agent_id == AgentMcpAccess.agent_id,
            )
            .order_by(AgentVersion.created_at.desc())
        )
        if grant.bindings and (grant.agent_id, grant.version_id) not in editable
    }
    if not candidates:
        return []
    # Restrict this view to versions actually bound by this account.
    versions = await session.scalars(
        select(WorkflowVersion.definition["nodes"]).where(
            WorkflowVersion.owner_id == owner,
            WorkflowVersion.workflow_id == flow.workflow_id,
        )
    )
    bound = {
        (b["agent_id"], b["version_id"])
        for nodes in versions
        for node in nodes
        if (b := node.get("binding"))
    }
    return [entry for key, entry in candidates.items() if key in bound]


def router(auth, manager):
    api = APIRouter(prefix="/api/workflows", tags=["workflows"])

    @api.get("")
    async def list_workflows(
        user: Annotated[User, Depends(auth.current_user)],
    ) -> list[WorkflowInfo]:
        async with manager.db.sessions.begin() as session:
            flows: list[WorkflowInfo] = []
            for release in await published(session, user.id):
                info = await workflow_info(session, user.id, release)
                info.previous_access = await previous_access(session, user.id, info)
                flows.append(info)
            return flows

    return api
