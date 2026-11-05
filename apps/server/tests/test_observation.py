import asyncio
import uuid
from contextlib import aclosing

from conftest import authenticated

from orchmesh.platform import sessions
from orchmesh.platform.observation import Observation, public_event
from orchmesh.storage import Task, TaskWait


async def seed(app, client):
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    root, child = str(uuid.uuid4()), str(uuid.uuid4())
    async with app.state.db.sessions.begin() as session:
        for identifier, parent in ((root, None), (child, root)):
            session.add(
                Task(
                    id=identifier,
                    root_id=root,
                    parent_id=parent,
                    owner_id=owner,
                    conversation_id=cid,
                    request_id=identifier,
                    prompt="test",
                    definition={"name": "Same agent"},
                    agent_id="shared-agent",
                    status="completed",
                )
            )
        session.add(TaskWait(waiter_id=root, dependency_id=child, root_id=root))
    return cid, root, child


async def test_graph_detail_ownership_and_stream_validation(app):
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid, root, child = await seed(app, one)
        graph = (await one.get(f"/api/conversations/{cid}/graph")).json()
        assert len(graph["nodes"]) == 1
        assert graph["nodes"][0]["call_count"] == 2
        assert {e["kind"] for e in graph["edges"]} == {"call"}
        assert graph["edges"][0]["source"] == "agent:shared-agent"
        assert graph["edges"][0]["target"] == "agent:shared-agent"
        assert graph["edges"][0]["task_ids"] == [child]
        assert (await one.get(f"/api/tasks/{root}")).json()["waiting_for"] == []
        for path in (
            f"/tasks/{child}",
            f"/tasks/{child}/history",
            f"/tasks/{child}/events",
            f"/conversations/{cid}/graph",
            f"/conversations/{cid}/graph/events",
        ):
            assert (await two.get("/api" + path)).status_code == 404
        response = await one.get(
            f"/api/tasks/{child}/events", headers={"Last-Event-ID": f"{root}:2"}
        )
        assert response.status_code == 422
        assert (
            await one.get(f"/api/tasks/{child}/history?after=-2")
        ).status_code == 422
        stream = await one.get(f"/api/tasks/{child}/events")
        assert "event: snapshot" in stream.text and "event: done" in stream.text


def test_public_events_exclude_private_headers_and_retry_diagnostics():
    def event(kind, data):
        return public_event("task", {"type": kind, "seq": 3, "time": 100, "data": data})

    assert event("request/header", {"secret": "credential"}) is None
    assert event("system/message", {"message": "private"}) is None
    assert event("user/message", {"source": {"kind": "orchmesh-continuation"}}) is None
    retry = event("llm/retry", {"retry": 1, "failure": {"secret": "credential"}})
    assert retry is not None and retry.data == {"retry": 1}
    ended = event("turn/end", {"reason": {"kind": "error", "message": "private"}})
    assert ended is not None and ended.data["reason"] == {"kind": "error"}


async def write_log(
    manager,
    task_id,
    *,
    incomplete=False,
    shared=False,
    turns=1,
    start_turn=1,
    append=False,
    private=False,
):
    # Produce real v4 persisted events through the official SDK, no JSONL mock.
    root = (
        manager.settings.data_dir / "dsh" / "sessions"
        if shared
        else manager.sandboxes.root(task_id) / "sessions"
    )
    root.mkdir(parents=True, exist_ok=True)
    script = """
import { Context } from '@deepseek-ai/cordis';
import * as Jsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
const ctx = new Context();
await ctx.plugin(Jsonl, { root: process.argv[1], compression: 'none' }).await();
const appending = process.argv[6] === 'append';
const h = appending
 ? await ctx.sessionPersistence.open(process.argv[2], 'write')
 : await ctx.sessionPersistence.create({version:4, id:process.argv[2],
    createdAt:1, isSeeded:false});
let seq = appending ? (await h.read(0)).events.length : 0;
const events = [];
const add = (type, data) => events.push({seq:seq++,time:100 + seq * 10,type,data});
for(let turn = Number(process.argv[5]);
    turn < Number(process.argv[5]) + Number(process.argv[4]); turn++) {
 add('turn/start', {turn});
 add('step/start', {turn,step:1});
 if(process.argv[7] === 'private') add('request/context', {
   provider:'test',model:'private-model-route'
 });
 add('step/end', {turn,step:1});
 add('turn/end', {turn,reason:{kind:'completed'}});
}
await h.append(process.argv[3] === 'incomplete' ? events.slice(0, 2) : events);
await h.flush(); await h.close(); await ctx.fiber.dispose();
"""
    proc = await asyncio.create_subprocess_exec(
        "node",
        "--input-type=module",
        "-e",
        script,
        str(root),
        task_id,
        "incomplete" if incomplete else "complete",
        str(turns),
        str(start_turn),
        "append" if append else "create",
        "private" if private else "public",
        cwd=manager.settings.runtime_dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, error = await proc.communicate()
    assert proc.returncode == 0, error.decode()


async def test_official_log_pagination_and_replay_after_reader_restart(app):
    one = await authenticated(app)
    async with aclosing(one):
        _, root, _ = await seed(app, one)
        manager = app.state.manager
        await write_log(manager, root)
        first = (await one.get(f"/api/tasks/{root}/history?limit=2")).json()
        assert [e["seq"] for e in first["events"]] == [0, 1]
        assert first["next_after"] == 1 and first["has_more"]
        # A fresh read model/process uses the same official sequence numbers.
        page = await Observation(manager).page(root, first["next_after"], 2)
        assert [e.seq for e in page.events] == [2, 3]
        assert not page.has_more
        replay = await one.get(
            f"/api/tasks/{root}/events", headers={"Last-Event-ID": f"{root}:1"}
        )
        assert f"id: {root}:3" in replay.text
        assert '"seq":0' not in replay.text
        assert "event: done" in replay.text
        full = await Observation(manager).page(root, -1, 100)
        assert len(full.events) == 4


async def test_open_turn_replay_does_not_invent_interruptions_or_mutate_log(app):
    manager = app.state.manager
    client = await authenticated(app)
    async with aclosing(client):
        _, task_id, _ = await seed(app, client)
        await write_log(manager, task_id, incomplete=True)
        log = next((manager.sandboxes.root(task_id) / "sessions").rglob("*.jsonl"))
        before = log.read_bytes()
        page = await Observation(manager).page(task_id, -1, 100)
        assert [e.type for e in page.events] == ["turn/start", "step/start"]
        assert (
            await sessions.stat(
                manager.settings, manager.sandboxes.root(task_id) / "sessions", task_id
            )
            == 2
        )
        assert log.read_bytes() == before


async def test_null_binding_uses_old_task_storage_even_when_shared_id_exists(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, task_id, _ = await seed(app, client)
        manager = app.state.manager
        await write_log(manager, task_id)
        await write_log(manager, task_id, shared=True, turns=2)
        async with manager.db.sessions() as session:
            task = await session.get(Task, task_id)
        root, session_id = sessions.binding(manager.settings, task)
        assert root == manager.sandboxes.root(task_id) / "sessions"
        assert session_id == task_id
        assert await sessions.stat(manager.settings, root, session_id) == 4
        assert (
            await sessions.stat(
                manager.settings,
                manager.settings.data_dir / "dsh" / "sessions",
                task_id,
            )
            == 8
        )
        page = await Observation(manager).page(task_id, -1, 100)
        assert [e.seq for e in page.events] == [0, 1, 2, 3]
        assert not page.has_more


async def test_shared_session_task_ranges_keep_native_sequences_and_stop_at_end(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, first, second = await seed(app, client)
        manager = app.state.manager
        session_id = str(uuid.uuid4())
        await write_log(manager, session_id, shared=True)
        await write_log(
            manager, session_id, shared=True, append=True, start_turn=2, private=True
        )
        async with manager.db.sessions.begin() as session:
            for task_id, start, end in ((first, 0, 4), (second, 4, 9)):
                task = await session.get(Task, task_id)
                task.session_id = session_id
                task.session_start_seq = start
                task.session_end_seq = end
        log = next((manager.settings.data_dir / "dsh" / "sessions").rglob("*.jsonl"))
        before = log.read_bytes()
        page = (await client.get(f"/api/tasks/{second}/history?limit=2")).json()
        assert [e["seq"] for e in page["events"]] == [4, 5]
        assert all(e["task_id"] == second for e in page["events"])
        assert page["next_after"] == 5 and page["has_more"]
        # A filtered private event still advances the real persistence cursor.
        private = (
            await client.get(f"/api/tasks/{second}/history?after=5&limit=1")
        ).json()
        assert private["events"] == []
        assert private["next_after"] == 6 and private["has_more"]
        final = await Observation(manager).page(second, private["next_after"], 2)
        assert [e.seq for e in final.events] == [7, 8]
        assert final.next_after == 8 and not final.has_more
        assert log.read_bytes() == before
        await write_log(manager, session_id, shared=True, append=True, start_turn=3)
        # Later turns in the same Session never expand a completed Task's range.
        first_page = await Observation(manager).page(first, -1, 100)
        assert [e.seq for e in first_page.events] == [0, 1, 2, 3]
        exhausted = await Observation(manager).page(second, 8, 100)
        assert exhausted.events == [] and exhausted.next_after == 8
        assert exhausted.log_available and not exhausted.has_more
        replay = await client.get(
            f"/api/tasks/{second}/events", headers={"Last-Event-ID": f"{second}:6"}
        )
        assert f"id: {second}:8" in replay.text
        assert '"seq":4' not in replay.text and '"seq":9' not in replay.text
        assert "event: done" in replay.text


async def test_shared_session_unassigned_and_unsealed_ranges_fail_closed(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, task_id, _ = await seed(app, client)
        manager = app.state.manager
        session_id = str(uuid.uuid4())
        await write_log(manager, session_id, shared=True)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.session_id = session_id
            task.status = "running"
        pending = await Observation(manager).page(task_id, -1, 100)
        assert not pending.log_available and pending.events == []
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.session_start_seq = 2
        active = await Observation(manager).page(task_id, -1, 100)
        assert [e.seq for e in active.events] == [2, 3]
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.status = "stopped"
        unsealed = await Observation(manager).page(task_id, -1, 100)
        assert not unsealed.log_available and unsealed.events == []


async def test_detail_uses_live_projection_and_ignores_completed_dependencies(app):

    from orchmesh.dsh.messages import Messages

    one = await authenticated(app)
    async with aclosing(one):
        cid, root, child = await seed(app, one)
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, root)
            task.status = "running"
            dependency = await session.get(Task, child)
            dependency.status = "running"
        app.state.manager.live[root] = Messages(
            [{"role": "assistant", "content": [{"type": "text", "text": "Live"}]}]
        )
        first = (await one.get(f"/api/tasks/{root}")).json()
        assert first["activity"] == "waiting_dependency"
        assert first["messages"][0]["content"][0]["text"] == "Live"
        async with app.state.db.sessions.begin() as session:
            dependency = await session.get(Task, child)
            dependency.status = "completed"
        graph = (await one.get(f"/api/conversations/{cid}/graph")).json()
        assert len(graph["edges"]) == 1
        assert graph["edges"][0]["kind"] == "call"
        assert (
            next(n for n in graph["calls"] if n["id"] == root)["activity"]
            == "executing"
        )
        detail = (await one.get(f"/api/tasks/{root}")).json()
        assert detail["activity"] == "executing"
        assert detail["waiting_for"] == []
        app.state.manager.live.clear()


async def test_agent_graph_aggregates_calls_versions_and_keeps_details(app):
    one = await authenticated(app)
    async with aclosing(one):
        cid, root, child = await seed(app, one)
        async with app.state.db.sessions.begin() as session:
            parent = await session.get(Task, root)
            parent.agent_id = None
            parent.version_id = "assistant-v1"
            existing = await session.get(Task, child)
            existing.version_id = "version-1"
            for identifier, agent, status, parent_id in (
                ("repeat", "draft:shared-agent", "running", root),
                ("reverse", None, "failed", child),
            ):
                session.add(
                    Task(
                        id=identifier,
                        root_id=root,
                        parent_id=parent_id,
                        owner_id=parent.owner_id,
                        conversation_id=cid,
                        request_id=identifier,
                        prompt=identifier,
                        definition={"name": "Same name"},
                        agent_id=agent,
                        version_id="version-2" if agent else "assistant-v1",
                        status=status,
                    )
                )
        graph = (await one.get(f"/api/conversations/{cid}/graph?root_id={root}")).json()
        assert len(graph["nodes"]) == 2
        target = next(n for n in graph["nodes"] if n["agent_id"] == "shared-agent")
        assert target["call_count"] == 2 and target["active_count"] == 1
        assert target["version_ids"] == ["version-1", "version-2"]
        forward = next(e for e in graph["edges"] if e["source"] == "builtin:assistant")
        assert forward["call_count"] == 2
        assert forward["status_counts"] == {"completed": 1, "running": 1}
        assert set(forward["task_ids"]) == {child, "repeat"}
        assert len(graph["edges"]) == 2  # Reverse calls stay directional.
        for task_id in forward["task_ids"]:
            detail = (await one.get(f"/api/tasks/{task_id}")).json()
            assert detail["parent_id"] == root
        empty = (
            await one.get(f"/api/conversations/{cid}/graph?root_id=missing")
        ).json()
        assert empty == {"nodes": [], "edges": [], "calls": [], "mcp_calls": []}


async def test_running_worker_with_other_pending_questions_remains_executing(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, root, _ = await seed(app, client)
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, root)
            task.status = "running"
            task.questions = [{"callId": "another-pending-question", "questions": []}]
        observation = Observation(app.state.manager)
        app.state.manager.live[root] = object()
        try:
            assert observation.node(task, []).activity == "executing"
            task.status = "waiting"
            assert observation.node(task, []).activity == "waiting_user"
        finally:
            app.state.manager.live.pop(root, None)


async def test_lifecycle_end_is_explicit_and_not_estimated(app):
    client = await authenticated(app)
    async with aclosing(client):
        cid, root, child = await seed(app, client)
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, child)
            task.status = "completed"
            task.finished_at = "2026-10-27T01:00:00+00:00"
        graph = (await client.get(f"/api/conversations/{cid}/graph")).json()
        calls = {call["id"]: call for call in graph["calls"]}
        assert calls[child]["finished_at"] == "2026-10-27T01:00:00+00:00"
        assert calls[root]["finished_at"] is None
        detail = (await client.get(f"/api/tasks/{child}")).json()
        assert detail["finished_at"] == calls[child]["finished_at"]
