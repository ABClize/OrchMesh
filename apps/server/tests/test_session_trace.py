"""One physical Session trace, independent from platform Task presentation."""

import asyncio
import json
import uuid
from contextlib import aclosing
from unittest.mock import AsyncMock

from conftest import authenticated
from sqlalchemy import select
from test_admin_task_deletion import promote
from test_observation import seed, write_log

from orchmesh.platform.observation import Observation
from orchmesh.platform.sessions import SessionLog
from orchmesh.storage import Task


async def native_tasks(app, client, *, first_end=4, second_start=4, second_end=8):
    cid, first, second = await seed(app, client)
    session_id = str(uuid.uuid4())
    async with app.state.db.sessions.begin() as session:
        for index, (identifier, start, end) in enumerate(
            ((first, 0, first_end), (second, second_start, second_end))
        ):
            task = await session.get(Task, identifier)
            task.session_id = session_id
            task.session_start_seq, task.session_end_seq = start, end
            task.parent_id, task.root_id = None, identifier
            task.prompt = f"Native request {index + 1}"
            task.created_at = f"2026-01-01T00:00:0{index}+00:00"
            task.messages = [
                {"role": "assistant", "content": [{"type": "text", "text": "SQL_ONLY"}]}
            ]
    return cid, first, second, session_id


async def trace(client, task_id, **params):
    response = await client.get(f"/api/tasks/{task_id}/session-history", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_shared_session_trace_reads_native_log_and_authorizes_exact_scope(app):
    owner = await authenticated(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(owner), aclosing(other):
        cid, first, second, session_id = await native_tasks(app, owner)
        manager = app.state.manager
        await write_log(manager, session_id, shared=True, turns=2)
        foreign_owner = uuid.UUID((await other.get("/api/me")).json()["id"])
        async with manager.db.sessions.begin() as session:
            first_row = await session.get(Task, first)
            # Only matching owner + Conversation + physical namespace annotate it.
            for identifier, user_id, conversation, native in (
                ("foreign-owner", foreign_owner, cid, session_id),
                ("foreign-conversation", first_row.owner_id, "other", session_id),
                (session_id, first_row.owner_id, cid, None),
                ("independent-child", first_row.owner_id, cid, "child-session"),
            ):
                session.add(
                    Task(
                        id=identifier,
                        root_id=first,
                        parent_id=first,
                        owner_id=user_id,
                        conversation_id=conversation,
                        request_id=identifier,
                        session_id=native,
                        session_start_seq=0,
                        session_end_seq=8,
                        prompt="MUST_NOT_LEAK_" + identifier,
                        definition={},
                        status="completed",
                    )
                )
        response = await trace(owner, second)
        assert response["session_id"] == session_id and not response["legacy"]
        assert response["conversation_id"] == cid
        assert [event["seq"] for event in response["events"]] == list(range(8))
        assert [event["task_id"] for event in response["events"]] == [first] * 4 + [
            second
        ] * 4
        assert {event["ownership"] for event in response["events"]} == {"task"}
        assert [(task["id"], task["ordinal"]) for task in response["tasks"]] == [
            (first, 1),
            (second, 2),
        ]
        assert all(not task["management_hidden"] for task in response["tasks"])
        assert response["available"] and not response["has_more"]
        assert response["next_after"] == 7
        assert "SQL_ONLY" not in json.dumps(response)
        assert "MUST_NOT_LEAK" not in json.dumps(response)
        detail = (await owner.get(f"/api/tasks/{first}")).json()
        assert detail["session_id"] == session_id and not detail["session_legacy"]
        assert (
            await other.get(f"/api/tasks/{first}/session-history")
        ).status_code == 404
        await promote(app, other)
        assert (await trace(other, first))["events"] == response["events"]
        for query in ("after=-2", "limit=0", "limit=501"):
            assert (
                await owner.get(f"/api/tasks/{first}/session-history?{query}")
            ).status_code == 422


async def test_session_trace_paginates_raw_hidden_events_without_changing_task_pages(
    app,
):
    client = await authenticated(app)
    async with aclosing(client):
        _, first, second, session_id = await native_tasks(app, client, second_end=9)
        manager = app.state.manager
        await write_log(manager, session_id, shared=True)
        await write_log(
            manager, session_id, shared=True, append=True, start_turn=2, private=True
        )
        await write_log(manager, session_id, shared=True, append=True, start_turn=3)
        page = await trace(client, first, limit=4)
        assert [event["seq"] for event in page["events"]] == [0, 1, 2, 3]
        assert page["next_after"] == 3 and page["has_more"]
        hidden = await trace(client, second, after=5, limit=1)
        assert hidden["events"] == []
        assert hidden["next_after"] == 6 and hidden["has_more"]
        tail = await trace(client, second, after=8, limit=4)
        assert [event["seq"] for event in tail["events"]] == [9, 10, 11, 12]
        assert tail["next_after"] == 12 and not tail["has_more"]
        assert all(event["task_id"] is None for event in tail["events"])
        assert all(event["ownership"] == "maintenance" for event in tail["events"])
        own = await Observation(manager).page(first, -1, 100)
        assert [event.seq for event in own.events] == [0, 1, 2, 3]
        assert not own.has_more


async def test_legacy_session_trace_keeps_task_local_log_and_open_tail_read_only(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, first, second = await seed(app, client)
        manager = app.state.manager
        await write_log(manager, first, incomplete=True)
        await write_log(manager, second)
        # A native Session with the same id is a different physical namespace.
        await write_log(manager, first, shared=True, turns=2)
        root = manager.sandboxes.root(first) / "sessions"
        before = {path: path.read_bytes() for path in root.rglob("*.jsonl")}
        response = await trace(client, first)
        assert response["legacy"] and response["session_id"] == first
        assert [task["id"] for task in response["tasks"]] == [first]
        assert [event["seq"] for event in response["events"]] == [0, 1]
        assert [event["type"] for event in response["events"]] == [
            "turn/start",
            "step/start",
        ]
        assert all(event["task_id"] == first for event in response["events"])
        assert {path: path.read_bytes() for path in root.rglob("*.jsonl")} == before
        detail = (await client.get(f"/api/tasks/{first}")).json()
        assert detail["session_id"] == first and detail["session_legacy"]


async def test_task_range_gaps_undispatched_metadata_and_tombstones_stay_distinct(app):
    client = await authenticated(app)
    async with aclosing(client):
        cid, first, second, session_id = await native_tasks(app, client, first_end=3)
        manager = app.state.manager
        await write_log(manager, session_id, shared=True, turns=2)
        async with manager.db.sessions.begin() as session:
            old = await session.get(Task, first)
            old.admin_deleted_at = "2026-01-02T00:00:00+00:00"
            old.prompt = "REMOVED_PROMPT_METADATA"
            old.status = "stopped"
            session.add(
                Task(
                    id="undispatched",
                    root_id="undispatched",
                    owner_id=old.owner_id,
                    conversation_id=cid,
                    request_id="undispatched",
                    session_id=session_id,
                    prompt="No native Turn yet",
                    definition={},
                    status="stopped",
                    session_end_seq=0,
                    created_at="2026-01-01T00:00:02+00:00",
                )
            )
        response = await trace(client, second)
        assert [(task["id"], task["ordinal"]) for task in response["tasks"]] == [
            (first, 1),
            (second, 2),
            ("undispatched", 3),
        ]
        hidden = response["tasks"][0]
        assert hidden["management_hidden"] and hidden["prompt"] == ""
        assert hidden["start_seq"] == 0 and hidden["end_seq"] == 3
        assert hidden["status"] == "stopped"
        assert hidden["root_id"] == first and hidden["parent_id"] is None
        assert all(not task["management_hidden"] for task in response["tasks"][1:])
        selected_hidden = await trace(client, first)
        assert selected_hidden["tasks"][0] == hidden
        assert "REMOVED_PROMPT_METADATA" not in json.dumps(response)
        # Native Turn 1 belongs to the stopped request, but its closure is outside
        # that request's physical range. It must not become Turn 2's request.
        assert response["events"][0]["task_id"] == first
        assert response["events"][3]["type"] == "turn/end"
        assert response["events"][3]["task_id"] is None
        assert response["events"][3]["ownership"] == "maintenance"
        undispatched = response["tasks"][-1]
        assert undispatched["start_seq"] is None and undispatched["end_seq"] == 0
        assert all(event["task_id"] != "undispatched" for event in response["events"])


async def test_unavailable_and_unmapped_native_session_do_not_invent_task_turns(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, first, _, session_id = await native_tasks(app, client)
        manager = app.state.manager
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, first)
            task.session_start_seq, task.session_end_seq = None, None
            task.status = "queued"
            # Only the anchor remains mapped to this physical Session.
            tasks = await session.execute(
                select(Task).where(Task.session_id == session_id)
            )
            for row in tasks.scalars():
                if row.id != first:
                    row.session_id = "another-session"
        pending = await trace(client, first)
        assert not pending["available"] and pending["events"] == []
        assert pending["tasks"][0]["start_seq"] is None
        assert pending["next_after"] == -1 and not pending["has_more"]
        await write_log(manager, session_id, shared=True)
        response = await trace(client, first)
        assert response["available"]
        assert all(event["task_id"] is None for event in response["events"])
        assert {event["ownership"] for event in response["events"]} == {"unmapped"}


async def test_native_fork_trace_marks_only_real_inherited_prefix(app):
    client = await authenticated(app)
    async with aclosing(client):
        _, first, _, session_id = await native_tasks(app, client)
        manager = app.state.manager
        source_id = "fork-source"
        await write_log(manager, source_id, shared=True)
        root = manager.settings.data_dir / "dsh" / "sessions"
        script = """
import {Context} from '@deepseek-ai/cordis';
import * as Jsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
import {buildForkSeed,SessionSeq} from '@deepseek-ai/dsh-session';
const c=new Context();
try {
 await c.plugin(Jsonl,{root:process.argv[1],compression:'none'}).await();
 const source=await c.sessionPersistence.open(process.argv[2],'read');
 const {events}=await source.read(0);
 await source.close();
 const seed=buildForkSeed(events,SessionSeq(3));
 const h=await c.sessionPersistence.create({version:4,id:process.argv[3],
   createdAt:1,isSeeded:true,parentSession:process.argv[2]}, {inheritedEventCount:4});
 await h.append(seed.concat([
  {seq:5,time:150,type:'turn/start',data:{turn:2}},
  {seq:6,time:160,type:'step/start',data:{turn:2,step:1}},
  {seq:7,time:170,type:'step/end',data:{turn:2,step:1}},
  {seq:8,time:180,type:'turn/end',data:{turn:2,reason:{kind:'completed'}}}
 ]));
 await h.flush(); await h.close();
} finally { await c.fiber.dispose(); }
"""
        proc = await asyncio.create_subprocess_exec(
            "node",
            "--input-type=module",
            "-e",
            script,
            str(root),
            source_id,
            session_id,
            cwd=manager.settings.runtime_dir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, error = await proc.communicate()
        assert proc.returncode == 0, error.decode()
        async with manager.db.sessions.begin() as session:
            row = await session.get(Task, first)
            row.session_start_seq, row.session_end_seq = 5, 9
            for other in await session.scalars(
                select(Task).where(Task.session_id == session_id)
            ):
                if other.id != first:
                    other.session_id = "another-session"
        before = {path: path.read_bytes() for path in root.rglob("*.jsonl")}
        response = await trace(client, first)
        assert [event["seq"] for event in response["events"]] == [
            0,
            1,
            2,
            3,
            5,
            6,
            7,
            8,
        ]
        assert all(
            event["task_id"] is None and event["ownership"] == "inherited"
            for event in response["events"][:4]
        )
        assert all(
            event["task_id"] == first and event["ownership"] == "task"
            for event in response["events"][4:]
        )
        marker = await trace(client, first, after=3, limit=1)
        assert marker["events"] == [] and marker["next_after"] == 4
        assert marker["has_more"]
        assert {path: path.read_bytes() for path in root.rglob("*.jsonl")} == before


async def test_trace_ownership_is_refreshed_after_physical_log_cut(app, monkeypatch):
    from orchmesh.platform import sessions

    client = await authenticated(app)
    async with aclosing(client):
        _, first, second, session_id = await native_tasks(app, client, first_end=None)
        manager = app.state.manager
        await write_log(manager, session_id, shared=True, turns=2)
        async with manager.db.sessions.begin() as session:
            (await session.get(Task, first)).status = "running"
            (await session.get(Task, second)).session_id = "not-dispatched-yet"
        physical_read = sessions.read

        async def finish_and_followup(*args):
            # A new writer can begin while the bounded persistence read is in
            # flight, after the preceding writer seals its immutable boundary.
            async with manager.db.sessions.begin() as session:
                previous = await session.get(Task, first)
                previous.status, previous.session_end_seq = "completed", 4
                (await session.get(Task, second)).session_id = session_id
            return await physical_read(*args)

        monkeypatch.setattr(sessions, "read", finish_and_followup)
        response = await trace(client, first)
        assert [event["task_id"] for event in response["events"]] == [first] * 4 + [
            second
        ] * 4
        assert [task["id"] for task in response["tasks"]] == [first, second]


async def test_continued_question_answer_is_human_input_in_same_task(app, monkeypatch):
    from orchmesh.platform import sessions

    client = await authenticated(app)
    async with aclosing(client):
        _, first, second, _ = await native_tasks(app, client, first_end=6)
        async with app.state.db.sessions.begin() as session:
            (await session.get(Task, second)).session_id = "independent-session"
        raw = [
            ("turn/start", {"turn": 1}),
            (
                "user/message",
                {
                    "content": [{"type": "text", "text": "PRIVATE_RUNTIME"}],
                    "source": {"kind": "runtime-context"},
                },
            ),
            ("turn/end", {"turn": 1, "reason": {"kind": "completed"}}),
            ("turn/start", {"turn": 2}),
            (
                "user/message",
                {
                    "content": [{"type": "text", "text": "用户回答：中文报告"}],
                    "source": {
                        "kind": "user-question-reply",
                        "callId": "question",
                        "outcome": "answered",
                    },
                },
            ),
            ("turn/end", {"turn": 2, "reason": {"kind": "completed"}}),
        ]
        events = [
            {"seq": seq, "time": seq + 100, "type": kind, "data": data}
            for seq, (kind, data) in enumerate(raw)
        ]
        monkeypatch.setattr(
            sessions, "read", AsyncMock(return_value=SessionLog(True, None, events))
        )
        response = await trace(client, first)
        answers = [
            event for event in response["events"] if event["type"] == "user/message"
        ]
        assert len(answers) == 1
        assert answers[0]["data"]["content"][0]["text"] == "用户回答：中文报告"
        assert answers[0]["task_id"] == first
        assert answers[0]["data"]["source"]["kind"] == "user-question-reply"
        assert len(response["tasks"]) == 1
        assert "PRIVATE_RUNTIME" not in json.dumps(response)
