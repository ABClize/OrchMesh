"""Published business workflows. Only server-defined operations can run."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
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
from .delivery import available_deliveries
from .publication import active_agent, live_version
from .tool_errors import PlatformToolError, validate_tool_arguments
from .workflow_dependencies import resolve
from .workflow_graph import Binding, Operation, Scope, WorkflowGraph, input_schema

Quantity = Annotated[int, Field(gt=0, le=1_000_000_000)]


class PackingInput(BaseModel, extra="forbid", strict=True):
    cups: Quantity = Field(description="订单总杯数")
    capacity: Quantity = Field(description="每箱容量，缺少时向用户确认")


class ShippingInput(PackingInput):
    warehouse: str = Field(
        min_length=1, max_length=100, pattern=r"\S", description="仓库名称"
    )


class ShippingPublication(BaseModel, extra="forbid"):
    stock: Binding
    packaging: Binding
    expected_version_id: str | None = None


class Node(BaseModel, extra="forbid", frozen=True):
    id: str
    name: str
    operation: Operation
    binding: Binding | None = None
    when: tuple[str, bool] | None = None
    needs: tuple[str, ...] = ()


class Release(BaseModel, extra="forbid", frozen=True):
    workflow_id: str
    version_id: str
    name: str
    description: str
    nodes: tuple[Node, ...]
    format_version: int = 1
    graph: WorkflowGraph | None = None
    scope: Scope = "whole"
    target: str = "output"

    @property
    def input_type(self):
        if self.graph is not None:
            return input_schema(
                self.graph, self.scope, self.target, {node.id for node in self.nodes}
            )
        return ShippingInput if self.workflow_id == "shipping" else PackingInput

    def catalog_entry(self) -> dict:
        if self.graph is not None:
            fields = list(self.graph.get(self.target).fields)
            if {"boxes", "last_box_cups", "empty_slots", "available_boxes"} <= set(
                fields
            ):
                fields.append("sufficient")
            return {
                **self.model_dump(
                    include={"workflow_id", "version_id", "name", "description"}
                ),
                "inputs": self.input_type.model_json_schema(),
                "outputs": fields,
            }
        return {
            **self.model_dump(
                include={"workflow_id", "version_id", "name", "description"}
            ),
            "inputs": self.input_type.model_json_schema(),
            "outputs": ["boxes", "last_box_cups", "empty_slots"]
            + (
                ["available_boxes", "sufficient", "advice"]
                if self.workflow_id == "shipping"
                else []
            ),
        }


PACKING_STEPS = (
    Node(id="input", name="校验订单", operation="input"),
    Node(id="packing", name="计算装箱", operation="pack", needs=("input",)),
)
PACKING = Release(
    workflow_id="packing",
    version_id="packing-v1",
    name="装箱复核",
    nodes=(
        *PACKING_STEPS,
        Node(id="output", name="交付装箱结果", operation="output", needs=("packing",)),
    ),
    description="按杯数和每箱容量计算箱数、尾箱杯数和空位，不查库存。",
)


def shipping(body: ShippingPublication) -> Release:
    return Release(
        workflow_id="shipping",
        version_id=str(uuid.uuid4()),
        name="出货复核",
        description="计算装箱，委派库存助手查询仓库可用箱数，尾箱有空位时请包装助手复核。",
        nodes=(
            *PACKING_STEPS,
            Node(
                id="stock",
                name="核对库存",
                operation="stock",
                needs=("input", "packing"),
                binding=body.stock,
            ),
            Node(
                id="partial",
                name="判断尾箱空位",
                operation="condition",
                needs=("packing",),
            ),
            Node(
                id="packaging",
                name="复核尾箱",
                operation="packaging",
                needs=("input", "packing", "partial"),
                when=("partial", True),
                binding=body.packaging,
            ),
            Node(
                id="full",
                name="全部装满",
                operation="full",
                needs=("partial",),
                when=("partial", False),
            ),
            Node(
                id="advice",
                name="汇合包装说明",
                operation="merge",
                needs=("packaging", "full"),
            ),
            Node(
                id="output",
                name="交付出货复核结果",
                operation="output",
                needs=("packing", "stock", "advice"),
            ),
        ),
    )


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
    return await session.scalars(
        select(WorkflowVersion)
        .where(WorkflowVersion.owner_id == owner, WorkflowVersion.current.is_(True))
        .order_by(WorkflowVersion.created_at, WorkflowVersion.id)
    )


async def callable_releases(session, owner):
    releases = [PACKING]
    for row in await published(session, owner):
        release = Release.model_validate(row.definition)
        if (await workflow_info(session, owner, release)).available:
            releases.append(release)
    return releases


async def discover(session, owner, query: str, limit: int, offset: int) -> dict:
    needle = query.strip().casefold()
    matches = [
        r.catalog_entry()
        for r in await callable_releases(session, owner)
        if needle in f"{r.workflow_id} {r.name} {r.description}".casefold()
    ]
    end = offset + limit
    return {
        "workflows": matches[offset:end],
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
    release = PACKING
    if request.workflow_id != "packing":
        row = await current_version(session, actor.owner_id, request.workflow_id)
        if row and row.id == request.version_id:
            release = Release.model_validate(row.definition)
    if (request.workflow_id, request.version_id) != (
        release.workflow_id,
        release.version_id,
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
            flows = [await workflow_info(session, user.id, PACKING)]
            for row in await published(session, user.id):
                info = await workflow_info(
                    session, user.id, Release.model_validate(row.definition)
                )
                info.previous_access = await previous_access(session, user.id, info)
                flows.append(info)
            return flows

    @api.post("/shipping", status_code=201)
    async def publish_shipping(
        body: ShippingPublication, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        """Publish only the predefined private template. No client-supplied graph."""
        async with manager.db.sessions.begin() as session:
            # Also serialize the first publish, where no pointer yet exists.
            await session.get(User, user.id, with_for_update=True)
            prior = await current_version(session, user.id, "shipping", write=True)
            if (prior.id if prior else None) != body.expected_version_id:
                raise HTTPException(409, "出货复核版本已变化，请刷新后确认。")
            release = shipping(body)
            for node in release.nodes:
                if binding := node.binding:
                    agent = await active_agent(session, binding.agent_id)
                    version = await live_version(session, agent, binding.version_id)
                    base = version.definition
                    if (
                        node.operation == "stock"
                        and "structured"
                        not in available_deliveries(base.get("tools"), base.get("mcps"))
                    ):
                        raise HTTPException(
                            422, "库存助手必须能交付可核验的结构化原件。"
                        )
            if prior:
                prior.current = False
                await session.flush()
            session.add(
                WorkflowVersion(
                    id=release.version_id,
                    owner_id=user.id,
                    workflow_id=release.workflow_id,
                    current=True,
                    definition=release.model_dump(mode="json"),
                )
            )
            return release.catalog_entry()

    return api
