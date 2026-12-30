"""Owner-scoped read models over platform tasks and scoped Harness history."""

import asyncio
import json
import math
import re
from collections import Counter
from collections.abc import AsyncIterable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, Field
from sqlalchemy import select, true
from sqlalchemy.orm import joinedload

from ..auth import bearer
from ..storage import (
    ACTIVE,
    AgentDefinition,
    Artifact,
    Conversation,
    Delegation,
    SandboxBinding,
    Task,
    TaskKind,
    User,
    utc,
)
from . import transcript
from .interactions import HumanAction, OperationNotice
from .views import (
    file_summary,
    human_actions,
    open_actions,
    operation_notices,
    task_activity,
)
from .workflow_graph import ToolKind, extractable_fields


class TaskNode(BaseModel):
    kind: TaskKind
    background_for: str | None = None
    id: str
    root_id: str
    parent_id: str | None
    conversation_id: str
    session_id: str | None
    session_legacy: bool
    agent_id: str | None
    version_id: str | None
    workflow_id: str | None = None
    name: str
    prompt: str
    status: str
    activity: str
    worker_attached: bool
    created_at: str
    finished_at: str | None = None
    error: str | None
    sandbox_requested: bool
    revision: int
    waiting_for: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    reused_tasks: list[str] = Field(default_factory=list)


class AgentNode(BaseModel):
    id: str
    agent_id: str | None
    name: str
    version_ids: list[str]
    task_ids: list[str]
    call_count: int
    active_count: int
    status_counts: dict[str, int]
    activity_counts: dict[str, int]


class AgentCallEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: Literal["call"] = "call"
    task_ids: list[str]
    call_count: int
    active_count: int
    status_counts: dict[str, int]


class McpCall(BaseModel):
    id: str
    task_id: str
    agent_node_id: str
    mcp_id: str
    server_name: str
    tool_name: str
    status: Literal["executing", "completed", "failed", "stopped", "unknown"]


class AgentGraph(BaseModel):
    nodes: list[AgentNode]
    edges: list[AgentCallEdge]
    calls: list[TaskNode]
    mcp_calls: list[McpCall] = Field(default_factory=list)


def agent_key(task: Task) -> str:
    if task.workflow_id:
        return "workflow:" + task.workflow_id
    if task.agent_id:
        return "agent:" + task.agent_id
    if task.background_for:
        return "builtin:worker"
    if task.is_report or task.version_id == "assistant-v1":
        return "builtin:assistant"
    # Unknown historical identity must not merge unrelated agents by display name.
    return "unknown:" + task.id


def observe_mcps(task: Task, messages: list[dict], *, attached: bool) -> list[McpCall]:
    """Reuse the task-local chat projection; never read credentials or full logs."""
    bindings = {
        binding["name"]: binding["id"]
        for binding in task.inputs.execution_spec.get("mcps", [])
        if isinstance(binding.get("name"), str) and isinstance(binding.get("id"), str)
    }
    calls: list[McpCall] = []
    pending: dict[str, McpCall] = {}
    for message in messages:
        if message.get("role") == "toolResult":
            key = message.get("toolCallId")
            if isinstance(key, str) and (call := pending.pop(key, None)):
                call.status = (
                    "unknown"
                    if message.get("isUnknown")
                    else "failed"
                    if message.get("isError")
                    else "completed"
                )
        if message.get("role") != "assistant":
            continue
        # A later local tool may reuse an earlier MCP call ID.
        pending.clear()
        for block in message.get("content", []):
            if block.get("type") != "toolCall":
                continue
            name, call_id = block.get("name"), block.get("id")
            if not isinstance(name, str) or not isinstance(call_id, str):
                continue
            match = re.fullmatch(r"mcp__([a-z][a-z0-9-]{0,31})__(.+)", name)
            if not match or call_id in pending:
                continue
            server, tool = match.groups()
            # Frozen bindings identify a shared connection across agents. Older
            # tasks without that snapshot cannot safely merge by namespace alone.
            mcp_id = (
                "mcp:" + bindings[server]
                if server in bindings
                else "mcp:task:" + task.id + ":" + server
            )
            pending[call_id] = McpCall(
                id=task.id + ":" + call_id,
                task_id=task.id,
                agent_node_id=agent_key(task),
                mcp_id=mcp_id,
                server_name=server,
                tool_name=tool,
                status=(
                    "executing"
                    if attached and task.status in ACTIVE
                    else "stopped"
                    if task.status == "cancelled"
                    else "unknown"
                ),
            )
            calls.append(pending[call_id])
    return calls


def aggregate_graph(tasks: list[Task], calls: list[TaskNode]) -> AgentGraph:
    identities = {t.id: agent_key(t) for t in tasks}
    groups: dict[str, list[TaskNode]] = {}
    pairs: dict[tuple[str, str], list[TaskNode]] = {}
    for call in calls:
        key = identities[call.id]
        groups.setdefault(key, []).append(call)
        caller = call.parent_id or call.background_for
        if caller in identities:
            pair = (identities[caller], key)
            pairs.setdefault(pair, []).append(call)
    nodes = []
    for key, items in sorted(groups.items()):
        latest = items[-1]
        nodes.append(
            AgentNode(
                id=key,
                agent_id=latest.agent_id,
                name=latest.name,
                version_ids=sorted({c.version_id for c in items if c.version_id}),
                task_ids=[c.id for c in items],
                call_count=len(items),
                active_count=sum(c.status in ACTIVE for c in items),
                status_counts=dict(Counter(c.status for c in items)),
                activity_counts=dict(Counter(c.activity for c in items)),
            )
        )
    edges = [
        AgentCallEdge(
            id="call:" + json.dumps([source, target], separators=(",", ":")),
            source=source,
            target=target,
            task_ids=[c.id for c in items],
            call_count=len(items),
            active_count=sum(c.status in ACTIVE for c in items),
            status_counts=dict(Counter(c.status for c in items)),
        )
        for (source, target), items in sorted(pairs.items())
    ]
    return AgentGraph(nodes=nodes, edges=edges, calls=calls)


def _suggested_fields(data: dict) -> dict[str, ToolKind]:
    source = (data.get("output") or {}).get("result")
    if data.get("status") != "succeeded" or not isinstance(source, str):
        return {}
    fields = extractable_fields(source)
    return {key: kind for key, (kind, _) in list(fields.items())[:32]}


class WorkflowStep(BaseModel):
    review_required: bool | None = None
    private_to_caller: bool = False
    inputs: dict | None = None
    started_at: str | None = None
    finished_at: str | None = None
    id: str
    name: str
    status: str
    output: dict | None = None
    json_fields: dict[str, ToolKind] = Field(default_factory=_suggested_fields)
    task_id: str | None = None
    error: str | None = None


class SkillUsage(BaseModel):
    name: str
    revision: str
    read: bool


async def workflow_skill_usage(session, task: Task, messages: list[dict]):
    if not task.inputs.execution_spec.get("workflow_node") or not task.agent_id:
        return None
    if not await session.scalar(
        select(AgentDefinition.id).where(
            AgentDefinition.id == task.agent_id,
            AgentDefinition.owner_id == task.owner_id,
        )
    ):
        return None
    # Use the task's effective bindings, not the latest draft. The transcript
    # only releases read arguments for a validated tool return.
    ok = {
        m["toolCallId"]
        for m in messages
        if m["role"] == "toolResult" and not m.get("isError")
    }
    paths = {
        path
        for m in messages
        if m["role"] == "assistant"
        for part in m["content"]
        if part.get("type") == "toolCall"
        and part.get("name") == "read"
        and part["id"] in ok
        and isinstance(path := part["arguments"].get("path"), str)
    }
    return [
        SkillUsage(
            name=s["name"],
            revision=s["revision"],
            read=f"/skills/{s['name']}/SKILL.md" in paths,
        )
        for s in task.definition.get("skills", [])
    ]


class TaskDetail(TaskNode):
    workflow_skills: list[SkillUsage] | None = None
    workflow_steps: list[WorkflowStep] = Field(default_factory=list)
    messages: list[dict]
    actions: list[HumanAction]
    notices: list[OperationNotice]
    artifacts: list[dict]
    result: str | None = None


class ObservedEvent(BaseModel):
    id: str
    task_id: str
    seq: int
    time: int
    type: str
    data: dict


class EventPage(BaseModel):
    events: list[ObservedEvent]
    next_after: int
    has_more: bool
    log_available: bool


class SessionTraceTask(BaseModel):
    id: str
    ordinal: int
    prompt: str
    management_hidden: bool
    status: str
    start_seq: int | None
    end_seq: int | None
    parent_id: str | None
    root_id: str
    created_at: str
    finished_at: str | None


class SessionTraceEvent(BaseModel):
    seq: int
    type: str
    time: int
    data: dict
    task_id: str | None
    ownership: Literal["task", "inherited", "maintenance", "unmapped"]


class SessionTrace(BaseModel):
    session_id: str
    legacy: bool
    conversation_id: str
    events: list[SessionTraceEvent]
    tasks: list[SessionTraceTask]
    next_after: int
    has_more: bool
    available: bool


# Explicit public payloads; never expose system prompts, request headers,
# tool-private metadata, or provider diagnostic envelopes.
FIELDS = {
    "llm/retry": ("turn", "step", "retryId", "retry", "maxRetries", "delayMs"),
    "llm/retry-started": ("turn", "step", "retryId", "retry"),
    "turn/start": ("turn",),
    "turn/end": ("turn", "reason"),
    "step/start": ("turn", "step"),
    "step/end": ("turn", "step"),
    "tool/call": ("turn", "step", "callId", "name", "arguments"),
    "tool/result": ("turn", "step", "message"),
    "assistant/message": ("turn", "step", "message", "usage", "interrupted"),
    "assistant/attempt": ("turn", "step"),
    "user/message": ("turn", "step", "content", "source"),
}


def public_data(event: dict) -> dict | None:
    kind, data = event["type"], event["data"]
    if kind not in FIELDS:
        return None
    if kind == "user/message" and data.get("source", {}).get("kind") not in (
        "user",
        "user-rpc",
        "user-question-reply",
    ):
        return None
    payload = {key: data[key] for key in FIELDS[kind] if key in data}
    if kind in ("assistant/message", "assistant/attempt"):
        # Only public timing scalars cross this boundary.
        timing = data.get("timing")
        if isinstance(timing, dict):
            first = timing.get("firstTokenTime")
            public_timing: dict[str, int | float | str | None] = {
                "firstTokenTime": first
                if isinstance(first, (int, float))
                and not isinstance(first, bool)
                and math.isfinite(first)
                else None
            }
            reason = timing.get("finishReason")
            if reason in ("stop", "tool-calls", "max-tokens", "aborted", "error"):
                public_timing["finishReason"] = reason
            payload["timing"] = public_timing
    if kind == "turn/end":
        payload["reason"] = {"kind": data.get("reason", {}).get("kind")}
    return payload


def public_event(task_id: str, event: dict) -> ObservedEvent | None:
    payload = public_data(event)
    if payload is None:
        return None
    return ObservedEvent(
        id=f"{task_id}:{event['seq']}",
        task_id=task_id,
        seq=event["seq"],
        time=event["time"],
        type=event["type"],
        data=payload,
    )


def event_page(task: Task, messages: list[dict], after: int, limit: int) -> EventPage:
    full = transcript.events(task, messages)
    raw = full[after + 1 : after + 1 + limit]
    return EventPage(
        events=[e for item in raw if (e := public_event(task.id, item))],
        next_after=raw[-1]["seq"] if raw else after,
        has_more=after + 1 + limit < len(full),
        log_available=True,
    )


async def conversation_owner(session, conversation_id: str, user: User):
    owner_id = await session.scalar(
        select(Conversation.user_id).where(
            Conversation.id == conversation_id,
            true() if user.is_superuser else Conversation.user_id == user.id,
        )
    )
    if owner_id is None and user.is_superuser:
        # Conversation deletion retains task logs for administrator diagnosis.
        owner_id = await session.scalar(
            select(Task.owner_id)
            .where(Task.conversation_id == conversation_id)
            .limit(1)
        )
    if owner_id is None:
        raise HTTPException(404, "Conversation not found")
    return owner_id


# Both relationships are scalar. Fetching them here saves two additional
# round trips for each poll without multiplying rows.
TASKS = select(Task).options(joinedload(Task.inputs), joinedload(Task.version))


async def owned_task(session, task_id: str, user: User) -> Task:
    task = await session.scalar(
        TASKS.where(
            Task.id == task_id,
            true() if user.is_superuser else Task.owner_id == user.id,
        )
    )
    if task is None:
        raise HTTPException(404, "Task not found")
    return task


class Observation:
    def __init__(self, manager):
        self.manager = manager

    def node(self, task: Task, actions, boxes, reused, active) -> TaskNode:
        attached = task.id in self.manager.active_runs and not task.outcome
        reasons = sorted({a.kind for a in actions})
        waits = sorted(
            {i for a in actions for i in (a.depends_on or []) if i in active}
        )
        return TaskNode(
            kind=task.kind,
            id=task.id,
            root_id=task.root_id,
            background_for=task.background_for,
            parent_id=task.parent_id,
            conversation_id=task.conversation_id,
            session_id=task.session_id
            if not task.foreground or task.legacy
            else task.conversation_id,
            session_legacy=task.legacy,
            agent_id=task.agent_id,
            version_id=task.workflow_version_id or task.version_id,
            workflow_id=task.workflow_id,
            name=task.definition.get("name", "Agent"),
            prompt=task.prompt,
            status=task.status,
            activity=task_activity(self.manager, task, reasons, bool(waits)),
            worker_attached=attached,
            created_at=utc(task.created_at).isoformat(),
            finished_at=utc(task.finished_at).isoformat() if task.finished_at else None,
            error=task.error,
            sandbox_requested=task.id in boxes
            or bool(task.inputs.execution_spec.get("sandbox")),
            waiting_for=waits,
            reasons=reasons,
            reused_tasks=sorted(reused),
            revision=task.revision,
        )

    async def graph(self, conversation_id: str, user: User, root_id: str | None):
        async with self.manager.db.sessions() as session:
            owner_id = await conversation_owner(session, conversation_id, user)
            query = TASKS.where(
                Task.conversation_id == conversation_id, Task.owner_id == owner_id
            )
            if root_id:
                query = query.where(Task.root_id == root_id)
            tasks = list(
                (await session.scalars(query.order_by(Task.created_at, Task.id))).all()
            )
            if not tasks:
                return aggregate_graph([], [])
            nodes, _ = await self.nodes(session, tasks)
            graph = aggregate_graph(tasks, nodes)
            for task in tasks:
                if task.inputs.execution_spec.get("mcps") or task.legacy:
                    graph.mcp_calls.extend(
                        observe_mcps(
                            task,
                            await transcript.display(session, task, self.manager.live),
                            attached=task.id in self.manager.active_runs,
                        )
                    )
            return graph

    async def nodes(self, session, tasks):
        ids = {t.id for t in tasks}
        active = {t.id for t in tasks if not t.outcome}
        pending = await open_actions(session, tasks)
        boxes = set(
            await session.scalars(
                select(SandboxBinding.task_id).where(SandboxBinding.task_id.in_(ids))
            )
        )
        shared = {i: set() for i in ids}
        for src, dst in await session.execute(
            select(Delegation.caller_id, Delegation.target_id).where(
                Delegation.caller_id.in_(ids),
                Delegation.target_id.in_(ids),
                Delegation.reused.is_(True),
            )
        ):
            shared[src].add(dst)
        return [
            self.node(t, pending[t.id], boxes, shared[t.id], active) for t in tasks
        ], pending

    async def detail(
        self, task_id: str, user: User, after: int | None = None
    ) -> tuple[TaskDetail, EventPage | None]:
        async with self.manager.db.sessions() as session:
            if session.get_bind().dialect.name == "postgresql":
                # Snapshot and durable cursor must describe the same commit.
                await session.connection(
                    execution_options={"isolation_level": "REPEATABLE READ"}
                )
            task = await owned_task(session, task_id, user)
            tree = list(
                await session.scalars(
                    TASKS.where(
                        Task.owner_id == task.owner_id,
                        Task.root_id == task.root_id,
                        Task.conversation_id == task.conversation_id,
                    )
                )
            )
            nodes, pending = await self.nodes(session, tree)
            node = next(n for n in nodes if n.id == task_id)
            files = await session.scalars(
                select(Artifact).where(
                    Artifact.task_id == task_id,
                    Artifact.owner_id == task.owner_id,
                    Artifact.conversation_id == task.conversation_id,
                )
            )
            # Read the saved transcript only once when no replaceable preview
            # is on screen. A preview must never advance Last-Event-ID.
            preview = (
                self.manager.live.get(task_id) if task.status == "running" else None
            )
            messages = await transcript.display(session, task, self.manager.live)
            page = None
            if after is not None:
                saved = await transcript.display(session, task) if preview else messages
                page = event_page(task, saved, after, 100)
            detail = TaskDetail(
                **node.model_dump(),
                workflow_skills=await workflow_skill_usage(session, task, messages),
                workflow_steps=[
                    WorkflowStep.model_validate(item)
                    for item in sorted(
                        (task.workflow_steps or {}).values(),
                        key=lambda item: item["position"],
                    )
                ],
                messages=messages,
                actions=human_actions(pending[task_id]),
                notices=await operation_notices(
                    session, task.owner_id, task.conversation_id, task.id
                ),
                artifacts=[file_summary(f) for f in files],
                result=(task.resolution or {}).get("summary"),
            )
            return detail, page

    async def session_trace(
        self, task_id: str, user: User, after: int, limit: int
    ) -> SessionTrace:
        async with self.manager.db.sessions() as session:
            anchor = await owned_task(session, task_id, user)
            group = (
                anchor.session_id
                if anchor.legacy or not anchor.foreground
                else anchor.conversation_id
            )
            query = (
                select(Task)
                .where(
                    Task.owner_id == anchor.owner_id,
                    Task.conversation_id == anchor.conversation_id,
                    Task.id == anchor.id if not anchor.foreground else Task.foreground,
                )
                .order_by(Task.created_at, Task.id)
            )
            rows = [
                t
                for t in await session.scalars(query)
                if t.legacy == anchor.legacy and (not t.legacy or t.session_id == group)
            ]
            events = []
            tasks = []
            count = 0
            for i, t in enumerate(rows, 1):
                start = count
                raw = transcript.events(t, await transcript.display(session, t))
                for item in raw:
                    if (
                        after < count <= after + limit
                        and (data := public_data(item)) is not None
                    ):
                        events.append(
                            SessionTraceEvent(
                                seq=count,
                                type=item["type"],
                                time=item["time"],
                                data=data,
                                task_id=t.id,
                                ownership="task",
                            )
                        )
                    count += 1
                tasks.append(
                    SessionTraceTask(
                        id=t.id,
                        ordinal=i,
                        prompt=t.prompt if not t.admin_hidden_at else "",
                        management_hidden=t.admin_hidden_at is not None,
                        status=t.status,
                        start_seq=start,
                        end_seq=count if t.outcome else None,
                        parent_id=t.parent_id,
                        root_id=t.root_id,
                        created_at=utc(t.created_at).isoformat(),
                        finished_at=utc(t.finished_at).isoformat()
                        if t.finished_at
                        else None,
                    )
                )
            return SessionTrace(
                session_id=group,
                legacy=anchor.legacy,
                conversation_id=anchor.conversation_id,
                tasks=tasks,
                events=events,
                next_after=max(after, min(after + limit, count - 1)),
                available=True,
                has_more=count > after + 1 + limit,
            )


def router(auth, manager) -> APIRouter:
    api = APIRouter(prefix="/api", tags=["Observation"])
    observation = Observation(manager)

    @api.get("/conversations/{conversation_id}/graph")
    async def graph(
        conversation_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        root_id: str | None = None,
    ) -> AgentGraph:
        return await observation.graph(conversation_id, user, root_id)

    async def graph_owner(
        conversation_id: str, user: Annotated[User, Depends(auth.stream_user)]
    ) -> None:
        async with manager.db.sessions() as session:
            await conversation_owner(session, conversation_id, user)

    @api.get(
        "/conversations/{conversation_id}/graph/events",
        response_class=EventSourceResponse,
        dependencies=[Depends(graph_owner)],
    )
    async def graph_events(
        conversation_id: str,
        request: Request,
        token: Annotated[str, Depends(bearer)],
        root_id: str | None = None,
    ) -> AsyncIterable[ServerSentEvent]:
        previous = None
        while not await request.is_disconnected():
            viewer = await auth.stream_identity(token)
            if viewer is None:
                yield ServerSentEvent(event="unauthorized", data={})
                return
            try:
                state = await observation.graph(conversation_id, viewer, root_id)
            except HTTPException:
                # The conversation can disappear between heartbeats.
                yield ServerSentEvent(event="unavailable", data={"retryable": True})
                return
            serialized = state.model_dump_json()
            if serialized != previous:
                yield ServerSentEvent(event="graph", data=state.model_dump())
                previous = serialized
            # Keep open while the conversation exists, including between runs.
            await asyncio.sleep(1)

    @api.get("/tasks/{task_id}")
    async def detail(
        task_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> TaskDetail:
        state, _ = await observation.detail(task_id, user)
        return state

    @api.get("/tasks/{task_id}/effective-prompt")
    async def effective_prompt(
        task_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        async with manager.db.sessions() as session:
            task = await owned_task(session, task_id, user)
            if task.agent_id and not user.is_superuser:
                author = await session.scalar(
                    select(AgentDefinition.owner_id).where(
                        AgentDefinition.id == task.agent_id
                    )
                )
                if author != user.id:
                    return {"available": False, "snapshot": None}
            snapshot = await transcript.effective_prompt(session, task)
            return {"available": snapshot is not None, "snapshot": snapshot}

    @api.get("/tasks/{task_id}/history")
    async def history(
        task_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        after: Annotated[int, Query(ge=-1)] = -1,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> EventPage:
        async with manager.db.sessions() as session:
            task = await owned_task(session, task_id, user)
            return event_page(
                task, await transcript.display(session, task), after, limit
            )

    @api.get("/tasks/{task_id}/session-history")
    async def session_history(
        task_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        after: Annotated[int, Query(ge=-1)] = -1,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> SessionTrace:
        return await observation.session_trace(task_id, user, after, limit)

    async def stream_owner(
        task_id: str,
        user: Annotated[User, Depends(auth.stream_user)],
        after: Annotated[int, Query(ge=-1)] = -1,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> None:
        parse_cursor(task_id, after, last_event_id)
        async with manager.db.sessions() as session:
            await owned_task(session, task_id, user)

    @api.get(
        "/tasks/{task_id}/events",
        response_class=EventSourceResponse,
        dependencies=[Depends(stream_owner)],
    )
    async def events(
        task_id: str,
        request: Request,
        token: Annotated[str, Depends(bearer)],
        after: Annotated[int, Query(ge=-1)] = -1,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> AsyncIterable[ServerSentEvent]:
        # Validation lives in a normal dependency below, before SSE headers.
        position = parse_cursor(task_id, after, last_event_id)
        previous = None
        while not await request.is_disconnected():
            viewer = await auth.stream_identity(token)
            if viewer is None:
                yield ServerSentEvent(event="unauthorized", data={})
                return
            try:
                state, page = await observation.detail(task_id, viewer, position)
                assert page is not None
            except HTTPException:
                yield ServerSentEvent(event="unavailable", data={"retryable": True})
                return
            serialized = state.model_dump_json()
            if serialized != previous:
                yield ServerSentEvent(event="snapshot", data=state.model_dump())
                previous = serialized
            if page.next_after != position:
                yield ServerSentEvent(
                    event="history",
                    data=page.model_dump(),
                    id=f"{task_id}:{page.next_after}",
                )
                position = page.next_after
            if (
                not page.has_more
                and state.status not in ACTIVE
                and not state.worker_attached
            ):
                yield ServerSentEvent(event="done", data={"after": position})
                return
            if not page.has_more:
                await asyncio.sleep(1)

    return api


def parse_cursor(task_id: str, after: int, last_event_id: str | None) -> int:
    if last_event_id is None:
        return after
    prefix, _, sequence = last_event_id.rpartition(":")
    try:
        value = int(sequence)
    except ValueError as exc:
        raise HTTPException(422, "Invalid Last-Event-ID") from exc
    if prefix != task_id or value < -1:
        raise HTTPException(422, "Invalid Last-Event-ID")
    return value
