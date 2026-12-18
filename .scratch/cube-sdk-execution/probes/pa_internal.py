"""Internal-only comparison for pa_catalog.py. No protocol imports or RPC."""

import asyncio

from orchmesh.platform.engine import ACTIVE, SETTLED
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import AgentDefinition, Task, TaskWait
from sqlalchemy import delete, select


def require(ok, code="TASK_UNAVAILABLE"):
    if not ok:
        raise PlatformToolError(code, "Invalid internal delegation")


class InternalCollaboration:
    def __init__(self, engine):
        self.engine = engine
        self.sessions = engine.db.sessions

    async def start(self, parent, args):
        target, prompt, key = (args[k] for k in ("agent_id", "task", "work_key"))
        require(all(isinstance(v, str) and v.strip() for v in (target, prompt, key)))
        require(len(key.strip()) <= 70 and not target.startswith("draft:"))
        request_id = f"internal:{parent.root_id}:{key.strip()}"
        async with self.sessions() as s:
            caller = await s.get(Task, parent.id)
            require(
                caller
                and caller.owner_id == parent.owner_id
                and caller.root_id == parent.root_id
            )
            require(
                caller.status in ACTIVE
                and "collaboration" in caller.definition["tools"]
            )
            old = await s.scalar(
                select(Task).where(
                    Task.owner_id == caller.owner_id, Task.request_id == request_id
                )
            )
            if old:
                ancestor = caller
                while ancestor:
                    require(ancestor.id != old.id, "COLLABORATION_WAIT_CYCLE")
                    ancestor = (
                        await s.get(Task, ancestor.parent_id)
                        if ancestor.parent_id
                        else None
                    )
                child_id = old.id
            else:
                agent = await s.get(AgentDefinition, target)
                require(
                    agent and agent.published_version and not agent.archived,
                    "AGENT_UNAVAILABLE",
                )
                child_id = None
        if child_id is None:
            child_id = await self.engine.admit(
                caller.owner_id,
                caller.conversation_id,
                prompt,
                request_id,
                agent_id=target,
                parent=caller,
            )
        async with self.sessions() as s:
            child = await s.get(Task, child_id)
            require(
                child
                and child.owner_id == caller.owner_id
                and child.root_id == caller.root_id
                and child.parent_id
            )
            require(
                child.agent_id == target and child.prompt == prompt, "WORK_KEY_CONFLICT"
            )
            return {"task_id": child.id, "status": child.status, "accepted": True}

    async def attach_waits(self, caller, ids, mode):
        require(mode in ("any", "all") and ids)
        async with self.sessions.begin() as s:
            root = await s.get(Task, caller.root_id, with_for_update=True)
            require(root and root.owner_id == caller.owner_id and root.status in ACTIVE)
            group = {
                t.id: t
                for t in await s.scalars(
                    select(Task).where(
                        Task.owner_id == caller.owner_id, Task.root_id == caller.root_id
                    )
                )
            }
            require(caller.id in group and all(i in group for i in ids))
            edges = list(
                await s.scalars(
                    select(TaskWait).where(TaskWait.root_id == caller.root_id)
                )
            )
            graph = {i: set() for i in group}
            for t in group.values():
                if t.parent_id:
                    graph[t.parent_id].add(t.id)
            for edge in edges:
                graph[edge.waiter_id].add(edge.dependency_id)
            stack, seen = list(ids), set()
            while stack:
                i = stack.pop()
                require(i != caller.id, "COLLABORATION_WAIT_CYCLE")
                if i not in seen:
                    stack.extend(graph[i])
                    seen.add(i)
            for i in dict.fromkeys(ids):
                await s.merge(
                    TaskWait(
                        root_id=caller.root_id,
                        waiter_id=caller.id,
                        dependency_id=i,
                        mode=mode,
                    )
                )
            require(group[caller.id].status in ACTIVE)
            group[caller.id].status = "waiting"

    async def finish_wait(self, caller, ids):
        async with self.sessions.begin() as s:
            root = await s.get(Task, caller.root_id, with_for_update=True)
            require(root and root.owner_id == caller.owner_id and root.status in ACTIVE)
            group = {
                t.id: t
                for t in await s.scalars(
                    select(Task).where(
                        Task.owner_id == caller.owner_id, Task.root_id == caller.root_id
                    )
                )
            }
            require(caller.id in group and all(i in group for i in ids))
            edges = list(
                await s.scalars(
                    select(TaskWait).where(
                        TaskWait.root_id == caller.root_id,
                        TaskWait.waiter_id == caller.id,
                    )
                )
            )
            require({e.dependency_id for e in edges} == set(ids))
            require(group[caller.id].status == "waiting")
            done = [group[i].status in SETTLED for i in ids]
            require(any(done) if edges[0].mode == "any" else all(done))
            group[caller.id].status = "running"
            await s.execute(
                delete(TaskWait).where(
                    TaskWait.root_id == caller.root_id,
                    TaskWait.waiter_id == caller.id,
                    TaskWait.dependency_id.in_(ids),
                )
            )
            return [{"task_id": i, "status": group[i].status} for i in ids]

    async def read_result(self, caller, identifier):
        async with self.sessions() as s:
            child = await s.get(Task, identifier)
            require(
                child
                and (child.owner_id, child.root_id) == (caller.owner_id, caller.root_id)
            )
            response = {"task_id": child.id, "status": child.status}
            if child.status in SETTLED:
                # This fixture only publishes a single, final assistant text.
                response["result"] = [
                    p["text"]
                    for m in child.messages[-1:]
                    if m["role"] == "assistant"
                    for p in m["content"]
                    if p["type"] == "text"
                ]
            return response


async def negative_tests(service, parent, child, other, args):
    async def rejects(op, code):
        try:
            await op
        except PlatformToolError as exc:
            assert exc.code == code
            return
        raise AssertionError("Unexpected permission")

    await rejects(service.read_result(parent, other.id), "TASK_UNAVAILABLE")
    await rejects(service.attach_waits(parent, [other.id], "any"), "TASK_UNAVAILABLE")
    await rejects(
        service.attach_waits(child, [parent.id], "all"), "COLLABORATION_WAIT_CYCLE"
    )
    await rejects(
        service.start(parent, {**args, "agent_id": "draft:" + args["agent_id"]}),
        "TASK_UNAVAILABLE",
    )
    await rejects(
        service.start(parent, {**args, "agent_id": parent.agent_id}),
        "WORK_KEY_CONFLICT",
    )


async def concurrent_start(service, parent, args):
    a, b = await asyncio.gather(
        service.start(parent, args), service.start(parent, args)
    )
    assert a["task_id"] == b["task_id"]
    return a


async def checkpoint(read, engine, parent, child, publisher):
    from fastapi import HTTPException
    from orchmesh.platform.observation import Observation
    from orchmesh.storage import User

    # Observe all parties through a new connection, before the answer wakes the child.
    rows = read(
        """
       SELECT p.status, e.mode, c.prompt, c.status, c.questions, c.messages
       FROM task p JOIN task_wait e ON e.waiter_id=p.id AND e.root_id=p.root_id
       JOIN task c ON c.id=e.dependency_id AND c.root_id=p.root_id AND c.owner_id=p.owner_id
       WHERE p.id=%s ORDER BY c.prompt
    """,
        parent,
    )
    assert len(rows) == 2 and all(r[:2] == ("waiting", "all") for r in rows)
    assert rows[0][2:4] == ("Price", "completed")
    assert rows[0][5][-1]["content"][0]["text"] == "12"
    assert rows[1][2:5] == ("Stock", "waiting", [{"callId": "pick"}])
    assert read(
        "SELECT id FROM task WHERE parent_id=%s AND status='waiting'", parent
    ) == [(child,)]
    assert read("SELECT count(*) FROM task_answer") == [(0,)]
    async with engine.db.sessions() as s:
        root = await s.get(Task, parent)
        owner = await s.get(User, root.owner_id)
        author = await s.get(User, publisher)
    panel = Observation(engine)
    graph = await panel.graph(root.conversation_id, owner, parent)
    assert sorted(c.activity for c in graph.calls) == [
        "completed",
        "waiting_dependency",
        "waiting_user",
    ]
    assert (await panel.detail(parent, owner)).waiting_for == [child]
    assert (await panel.detail(child, owner)).questions == [{"callId": "pick"}]
    try:
        await panel.detail(child, author)
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("publisher could read user's child task")
