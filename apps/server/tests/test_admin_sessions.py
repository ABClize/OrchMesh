"""Group root turns by logical conversation and each child by its private history."""

import uuid
from contextlib import aclosing
from datetime import timedelta

from conftest import authenticated
from scenarios import task_row
from test_admin_task_deletion import promote

from orchmesh.storage import Conversation, now_utc


async def get(client, path, **params):
    response = await client.get("/api/admin/" + path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_session_pagination_counts_conversations_separately_from_turns(app):
    async with aclosing(await authenticated(app)) as admin:
        assert (await admin.get("/api/admin/task-sessions")).status_code == 403
        await promote(app, admin)
        owner = uuid.UUID((await admin.get("/api/me")).json()["id"])
        now = now_utc()
        async with app.state.db.sessions.begin() as s:
            s.add(Conversation(id="chat", user_id=owner, title="Many turns"))
            for n in range(51):
                s.add(
                    task_row(
                        owner,
                        "chat",
                        tid=f"large-{n:03}",
                        created=now + timedelta(seconds=n),
                    )
                )
            for n in range(52):
                s.add(
                    task_row(
                        owner, f"single-{n}", created=now - timedelta(seconds=n + 1)
                    )
                )
        first = await get(admin, "task-sessions")
        second = await get(admin, "task-sessions", offset=50)
        assert first["total"] == second["total"] == 53
        assert first["task_total"] == 103
        assert len(first["items"]) == 50 and len(second["items"]) == 3
        large = first["items"][0]
        assert large["session_id"] == "chat" and large["anchor_task_id"] == "large-000"
        assert large["statuses"] == {"succeeded": 51}
        assert len({x["key"] for x in first["items"] + second["items"]}) == 53
        assert await get(admin, "task-sessions") == first
        tasks = await get(
            admin,
            "tasks",
            session_id="chat",
            legacy_session="false",
            conversation_id="chat",
        )
        assert tasks["total"] == 51 and len(tasks["items"]) == 50
        assert tasks["items"][0]["id"] == "large-050"
        oldest = await get(admin, "tasks", session_id="chat", order="oldest")
        assert oldest["items"][0]["id"] == "large-000"
        assert oldest["items"][0]["session_order"] == 1


async def test_sessions_separate_children_other_owners_and_legacy_records(app):
    async with aclosing(await authenticated(app)) as admin:
        await promote(app, admin)
        owner = uuid.UUID((await admin.get("/api/me")).json()["id"])
        deleted = uuid.uuid4()
        async with app.state.db.sessions.begin() as s:
            s.add(Conversation(id="chat", user_id=owner, title="private title"))
            s.add(task_row(owner, "chat", tid="one"))
            s.add(task_row(owner, "chat", tid="two"))
            s.add(task_row(owner, "chat", tid="three", root="one", parent="one"))
            s.add(task_row(deleted, "chat", tid="other"))
            s.add(task_row(owner, "deleted", tid="removed"))
            old = task_row(owner, "chat", tid="imported", legacy=True)
            old.inputs.session_key = "chat"
            s.add(old)
        groups = await get(admin, "task-sessions")
        assert groups["total"] == 5 and groups["task_total"] == 6
        rows = {r["anchor_task_id"]: r for r in groups["items"]}
        assert rows["other"]["owner"] == "已删除账户"
        assert rows["other"]["title"] == rows["removed"]["title"] == "来源会话已移除"
        assert (
            rows["one"]["title"] == "private title" and rows["one"]["task_count"] == 2
        )
        assert rows["three"]["kind"] == "child" and rows["three"]["parent_id"] == "one"
        assert rows["imported"]["legacy"]
        assert len({r["key"] for r in rows.values()}) == 5
        public = await get(
            admin, "tasks", session_id="chat", owner_id=owner, legacy_session="false"
        )
        assert {r["id"] for r in public["items"]} == {"one", "two"}


async def test_filters_do_not_renumber_turns_or_unhide_records(app):
    async with aclosing(await authenticated(app)) as admin:
        await promote(app, admin)
        owner = uuid.UUID((await admin.get("/api/me")).json()["id"])
        now = now_utc()
        async with app.state.db.sessions.begin() as s:
            for i, (tid, outcome) in enumerate(
                [
                    ("hidden", "succeeded"),
                    ("failed", "failed"),
                    ("match", "succeeded"),
                    ("busy", None),
                ]
            ):
                task = task_row(
                    owner,
                    "chat",
                    tid=tid,
                    created=now + timedelta(seconds=i),
                    agent="draft:target",
                    prompt="100% " + tid,
                    outcome=outcome,
                )
                if tid == "hidden":
                    task.admin_hidden_at = now
                s.add(task)
            s.add(
                task_row(owner, "old", created=now - timedelta(days=40), agent="target")
            )
        groups = await get(admin, "task-sessions", agent_id="target", period="1")
        assert groups["total"] == 1 and groups["task_total"] == 3
        assert groups["items"][0]["statuses"] == {
            "succeeded": 1,
            "running": 1,
            "failed": 1,
        }
        tasks = await get(
            admin, "tasks", session_id="chat", status="succeeded", search="100%"
        )
        assert tasks["total"] == 1
        assert tasks["items"][0]["session_order"] == 3
        assert (await get(admin, "task-sessions", search="_"))["total"] == 0
        app.state.manager.live["busy"] = []
        assert (await get(admin, "task-sessions", worker="attached"))["task_total"] == 0
        app.state.manager.active_runs.add("busy")
        try:
            attached = await get(admin, "task-sessions", worker="attached")
            assert attached["task_total"] == 1
            assert attached["items"][0]["anchor_task_id"] == "busy"
        finally:
            app.state.manager.live.clear()
            app.state.manager.active_runs.clear()
