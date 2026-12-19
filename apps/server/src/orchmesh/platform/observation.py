"""Owner-scoped read models over platform tasks and official DSH logs."""

import asyncio
import copy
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

from ..auth import bearer
from ..storage import Artifact, Conversation, Task, PendingAction, User
from . import sessions
from ..storage import ACTIVE


class TaskNode(BaseModel):
    id: str
    root_id: str
    parent_id: str | None
    conversation_id: str
    session_id: str | None
    session_legacy: bool
    agent_id: str | None
    version_id: str | None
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
    if task.agent_id:
        return "agent:" + task.agent_id.removeprefix("draft:")
    if task.version_id in ("assistant-v1", "builder-v1"):
        return "builtin:" + task.version_id.removesuffix("-v1")
    # Unknown historical identity must not merge unrelated agents by display name.
    return "unknown:" + task.id


def observe_mcps(task: Task, messages: list[dict], *, attached: bool) -> list[McpCall]:
    """Reuse the task-local chat projection; never read credentials or full logs."""
    bindings = {
        binding["name"]: binding["id"]
        for binding in task.definition.get("mcps", [])
        if isinstance(binding.get("name"), str) and isinstance(binding.get("id"), str)
    }
    results = {
        message.get("toolCallId"): message
        for message in messages
        if message.get("role") == "toolResult"
    }
    calls: dict[str, McpCall] = {}
    for message in messages:
        if message.get("role") != "assistant":
            continue
        for block in message.get("content", []):
            if block.get("type") != "toolCall":
                continue
            name, call_id = block.get("name"), block.get("id")
            if not isinstance(name, str) or not isinstance(call_id, str):
                continue
            match = re.fullmatch(r"mcp__([a-z][a-z0-9-]{0,31})__(.+)", name)
            if not match:
                continue
            server, tool = match.groups()
            # Frozen bindings identify a shared connection across agents. Older
            # tasks without that snapshot cannot safely merge by namespace alone.
            mcp_id = (
                "mcp:" + bindings[server]
                if server in bindings
                else "mcp:task:" + task.id + ":" + server
            )
            result = results.get(call_id)
            status = (
                ("failed" if result.get("isError") else "completed")
                if result is not None
                else "executing"
                if attached and task.status in ACTIVE
                else "stopped"
                if task.status == "stopped"
                else "unknown"
            )
            calls[call_id] = McpCall(
                id=task.id + ":" + call_id,
                task_id=task.id,
                agent_node_id=agent_key(task),
                mcp_id=mcp_id,
                server_name=server,
                tool_name=tool,
                status=status,
            )
    return list(calls.values())


def aggregate_graph(tasks: list[Task], calls: list[TaskNode]) -> AgentGraph:
    identities = {t.id: agent_key(t) for t in tasks}
    groups: dict[str, list[TaskNode]] = {}
    pairs: dict[tuple[str, str], list[TaskNode]] = {}
    for call in calls:
        key = identities[call.id]
        groups.setdefault(key, []).append(call)
        if call.parent_id in identities:
            pair = (identities[call.parent_id], key)
            pairs.setdefault(pair, []).append(call)
    nodes = []
    for key, items in sorted(groups.items()):
        latest = items[-1]
        nodes.append(
            AgentNode(
                id=key,
                agent_id=latest.agent_id.removeprefix("draft:")
                if latest.agent_id
                else None,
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


class TaskDetail(TaskNode):
    messages: list[dict]
    questions: list[dict]
    artifacts: list[dict]
    waiting_for: list[str]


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
        # session-info derives this through the pinned SDK. Keep only scalars,
        # never its raw stream, provider errors, or future timing envelope fields.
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


class Observation:
    def __init__(self, manager):
        self.manager = manager
        self.read_slots = asyncio.Semaphore(4)

    async def owned_task(self, task_id: str, user: User) -> Task:
        async with self.manager.db.sessions() as session:
            task = await session.scalar(
                select(Task).where(
                    Task.id == task_id,
                    true() if user.is_superuser else Task.owner_id == user.id,
                )
            )
            if task is None:
                raise HTTPException(404, "Task not found")
            return task

    def node(self, task: Task, waits: list[str]) -> TaskNode:
        attached = task.id in self.manager.live
        activity = task.status
        if task.status in ACTIVE:
            if task.questions and not (attached and task.status == "running"):
                activity = "waiting_user"
            elif waits:
                activity = "waiting_dependency"
            elif attached:
                activity = "executing"
            elif task.status != "queued":
                activity = "resuming_or_transitioning"
        return TaskNode(
            id=task.id,
            root_id=task.root_id,
            parent_id=task.parent_id,
            conversation_id=task.conversation_id,
            session_id=task.session_id if task.session_id is not None else task.id,
            session_legacy=task.session_id is None,
            agent_id=task.agent_id,
            version_id=task.version_id,
            name=task.definition.get("name", "Agent"),
            prompt=task.prompt,
            status=task.status,
            activity=activity,
            worker_attached=attached,
            created_at=task.created_at,
            finished_at=task.finished_at,
            error=task.error,
            sandbox_requested=task.sandbox,
            revision=task.revision,
        )

    async def graph(self, conversation_id: str, user: User, root_id: str | None):
        async with self.manager.db.sessions() as session:
            owned = await session.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id,
                    true() if user.is_superuser else Conversation.user_id == user.id,
                )
            )
            owner_id = owned.user_id if owned else None
            if owner_id is None and user.is_superuser:
                # Conversation deletion retains task logs for administrator diagnosis.
                owner_id = await session.scalar(
                    select(Task.owner_id)
                    .where(Task.conversation_id == conversation_id)
                    .limit(1)
                )
            if owner_id is None:
                raise HTTPException(404, "Conversation not found")
            query = select(Task).where(
                Task.conversation_id == conversation_id, Task.owner_id == owner_id
            )
            if root_id:
                query = query.where(Task.root_id == root_id)
            tasks = list(
                (await session.scalars(query.order_by(Task.created_at, Task.id))).all()
            )
            ids = {task.id for task in tasks}
            active_ids = {task.id for task in tasks if task.status in ACTIVE}
            waits = (
                list(
                    (
                        await session.scalars(
                            select(TaskWait).where(
                                TaskWait.waiter_id.in_(ids),
                                TaskWait.dependency_id.in_(active_ids),
                            )
                        )
                    ).all()
                )
                if ids
                else []
            )
        graph = aggregate_graph(
            tasks,
            [
                self.node(t, [w.dependency_id for w in waits if w.waiter_id == t.id])
                for t in tasks
            ],
        )
        graph.mcp_calls = [
            call
            for task in tasks
            for call in observe_mcps(
                task,
                self.manager.live[task.id].messages
                if task.id in self.manager.live
                else task.messages,
                attached=task.id in self.manager.live,
            )
        ]
        return graph

    async def detail(self, task_id: str, user: User) -> TaskDetail:
        task = await self.owned_task(task_id, user)
        async with self.manager.db.sessions() as session:
            waits = list(
                (
                    await session.scalars(
                        select(Task.id)
                        .join(TaskWait, TaskWait.dependency_id == Task.id)
                        .where(
                            TaskWait.waiter_id == task.id,
                            Task.owner_id == task.owner_id,
                            Task.status.in_(ACTIVE),
                        )
                    )
                ).all()
            )
            files = list(
                (
                    await session.scalars(
                        select(Artifact).where(
                            Artifact.task_id == task.id,
                            Artifact.owner_id == task.owner_id,
                        )
                    )
                ).all()
            )
        live = self.manager.live.get(task.id)
        return TaskDetail(
            **self.node(task, waits).model_dump(),
            messages=copy.deepcopy(live.messages if live else task.messages),
            questions=task.questions,
            waiting_for=waits,
            artifacts=[
                {
                    "id": f.id,
                    "name": f.name,
                    "size": f.size,
                    "path": f"@artifacts/{f.id}/{f.name}",
                }
                for f in files
            ],
        )

    async def page(self, task_id: str, after: int, limit: int) -> EventPage:
        async with self.manager.db.sessions() as session:
            task = await session.get(Task, task_id)
        if task is None:
            raise HTTPException(404, "Task not found")
        start, end = 0, None
        if task.session_id is not None:
            start, end = task.session_start_seq, task.session_end_seq
        # A shared Session cannot be read until this Task owns a fixed range.
        # Terminal ranges are sealed only after their writer has actually exited.
        if start is None or (
            task.session_id is not None and end is None and task.status not in ACTIVE
        ):
            return EventPage(
                events=[], next_after=after, has_more=False, log_available=False
            )
        if start < 0 or end is not None and end < start:
            raise HTTPException(503, "Session log range temporarily unavailable")
        root, session_id = sessions.binding(self.manager.settings, task)
        offset = max(after + 1, start)
        length = limit + 1
        if end is not None:
            length = max(0, min(length, end - offset))
        async with self.read_slots:
            try:
                result = await sessions.read(
                    self.manager.settings, root, session_id, offset, length
                )
            except RuntimeError as exc:
                raise HTTPException(503, str(exc)) from exc
        raw = result.events[:limit]
        return EventPage(
            events=[p for e in raw if (p := public_event(task_id, e)) is not None],
            next_after=raw[-1]["seq"] if raw else after,
            has_more=len(result.events) > limit,
            log_available=result.available,
        )

    async def session_trace(
        self, task_id: str, user: User, after: int, limit: int
    ) -> SessionTrace:
        anchor = await self.owned_task(task_id, user)
        legacy = anchor.session_id is None
        root, session_id = sessions.binding(self.manager.settings, anchor)
        async with self.read_slots:
            try:
                log = await sessions.read(
                    self.manager.settings, root, session_id, after + 1, limit + 1
                )
            except RuntimeError as exc:
                raise HTTPException(503, str(exc)) from exc
        # Read ownership after the physical cut. A preceding writer may seal and
        # a followup may start during the read; its input requires a committed
        # Task boundary, so this order cannot attribute it to a stale open range.
        async with self.manager.db.sessions() as session:
            statement = select(Task).where(
                Task.owner_id == anchor.owner_id,
                Task.conversation_id == anchor.conversation_id,
                Task.id == anchor.id
                if legacy
                else Task.session_id == anchor.session_id,
            )
            tasks = list(
                await session.scalars(
                    statement.order_by(
                        Task.created_at,
                        Task.session_start_seq.asc().nulls_last(),
                        Task.id,
                    )
                )
            )
        raw = log.events[:limit]
        events = []
        for event in raw:
            payload = public_data(event)
            if payload is None:
                continue
            owner, ownership = event_owner(
                event["seq"], tasks, legacy, log.inherited_event_count
            )
            events.append(
                SessionTraceEvent(
                    seq=event["seq"],
                    type=event["type"],
                    time=event["time"],
                    data=payload,
                    task_id=owner,
                    ownership=ownership,
                )
            )
        return SessionTrace(
            session_id=session_id,
            legacy=legacy,
            conversation_id=anchor.conversation_id,
            events=events,
            tasks=[
                SessionTraceTask(
                    id=task.id,
                    ordinal=index,
                    prompt=task.prompt if task.admin_deleted_at is None else "",
                    management_hidden=task.admin_deleted_at is not None,
                    status=task.status,
                    start_seq=task.session_start_seq,
                    end_seq=task.session_end_seq,
                    parent_id=task.parent_id,
                    root_id=task.root_id,
                    created_at=task.created_at,
                    finished_at=task.finished_at,
                )
                for index, task in enumerate(tasks, 1)
            ],
            next_after=raw[-1]["seq"] if raw else after,
            has_more=len(log.events) > limit,
            available=log.available,
        )


def event_owner(
    seq: int, tasks: list[Task], legacy: bool, inherited_count: int
) -> tuple[str | None, Literal["task", "inherited", "maintenance", "unmapped"]]:
    if seq < inherited_count:
        return None, "inherited"
    if not tasks:
        return None, "unmapped"
    if legacy:
        return tasks[0].id, "task"
    owners = [
        task
        for task in tasks
        if task.session_start_seq is not None
        and task.session_start_seq <= seq
        and (task.session_end_seq is None or seq < task.session_end_seq)
    ]
    if len(owners) == 1:
        return owners[0].id, "task"
    if owners or not any(task.session_start_seq is not None for task in tasks):
        return None, "unmapped"
    return None, "maintenance"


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
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ):
        await observation.graph(conversation_id, user, None)

    @api.get(
        "/conversations/{conversation_id}/graph/events",
        response_class=EventSourceResponse,
        dependencies=[Depends(graph_owner)],
    )
    async def graph_events(
        conversation_id: str,
        request: Request,
        user: Annotated[User, Depends(auth.current_user)],
        token: Annotated[str, Depends(bearer)],
        root_id: str | None = None,
    ) -> AsyncIterable[ServerSentEvent]:
        previous = None
        while not await request.is_disconnected():
            if not await auth.valid_token(token):
                yield ServerSentEvent(event="unauthorized", data={})
                return
            state = await observation.graph(conversation_id, user, root_id)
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
        return await observation.detail(task_id, user)

    @api.get("/tasks/{task_id}/effective-prompt")
    async def effective_prompt(
        task_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        await observation.owned_task(task_id, user)
        path = observation.manager.sandboxes.root(task_id) / "effective-prompt.json"
        if not path.exists():
            return {"available": False, "snapshot": None}
        if path.stat().st_size > 16 * 1024 * 1024:
            raise HTTPException(413, "提示词记录过大，暂不支持在线查看。")
        try:
            snapshot = json.loads(await asyncio.to_thread(path.read_text))
        except (OSError, ValueError):
            raise HTTPException(503, "提示词记录暂时无法读取，请重试。") from None
        return {"available": True, "snapshot": snapshot}

    @api.get("/tasks/{task_id}/history")
    async def history(
        task_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        after: Annotated[int, Query(ge=-1)] = -1,
        limit: Annotated[int, Query(ge=1, le=500)] = 100,
    ) -> EventPage:
        await observation.owned_task(task_id, user)
        return await observation.page(task_id, after, limit)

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
        user: Annotated[User, Depends(auth.current_user)],
        after: Annotated[int, Query(ge=-1)] = -1,
        last_event_id: Annotated[str | None, Header()] = None,
    ):
        parse_cursor(task_id, after, last_event_id)
        await observation.owned_task(task_id, user)

    @api.get(
        "/tasks/{task_id}/events",
        response_class=EventSourceResponse,
        dependencies=[Depends(stream_owner)],
    )
    async def events(
        task_id: str,
        request: Request,
        user: Annotated[User, Depends(auth.current_user)],
        token: Annotated[str, Depends(bearer)],
        after: Annotated[int, Query(ge=-1)] = -1,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> AsyncIterable[ServerSentEvent]:
        # Validation lives in a normal dependency below, before SSE headers.
        position = parse_cursor(task_id, after, last_event_id)
        previous = None
        while not await request.is_disconnected():
            if not await auth.valid_token(token):
                yield ServerSentEvent(event="unauthorized", data={})
                return
            try:
                state = await observation.detail(task_id, user)
                page = await observation.page(task_id, position, 100)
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
