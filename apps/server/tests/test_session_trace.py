from contextlib import aclosing

from conftest import authenticated
from scenarios import seed, task_row

from orchmesh.platform import transcript
from orchmesh.storage import Task, now_utc


async def test_session_groups_root_tasks_excluding_children_and_foreign_sessions(app):
    async with (
        aclosing(await authenticated(app)) as one,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        cid, root, child = await seed(app, one)
        async with app.state.db.sessions.begin() as session:
            parent = await session.get(Task, root)
            second = task_row(parent.owner_id, cid, prompt="followup")
            session.add(second)
            parent.admin_hidden_at = now_utc()
        route = f"/api/tasks/{second.id}/session-history"
        assert (await other.get(route)).status_code == 404
        full = (await one.get(route)).json()
        assert full["session_id"] == cid
        assert [t["id"] for t in full["tasks"]] == [root, second.id]
        assert full["tasks"][0]["management_hidden"]
        assert not full["tasks"][0]["prompt"]
        assert all(
            e["ownership"] == "task" and e["task_id"] != child for e in full["events"]
        )
        assert full["tasks"][0]["end_seq"] == full["tasks"][1]["start_seq"]
        branch = (await one.get(f"/api/tasks/{child}/session-history")).json()
        assert branch["session_id"] != cid and [t["id"] for t in branch["tasks"]] == [
            child
        ]
        after = -1
        received = []
        for _ in range(20):
            page = (await one.get(route, params={"after": after, "limit": 1})).json()
            assert page["next_after"] > after
            after = page["next_after"]
            received.extend(page["events"])
            if not page["has_more"]:
                break
        assert received == full["events"]


async def test_hidden_event_still_advances_the_session_cursor(app, monkeypatch):
    async with aclosing(await authenticated(app)) as client:
        _, tid, _ = await seed(app, client)
        monkeypatch.setattr(
            transcript,
            "events",
            lambda *args: [
                {"type": "private", "time": 0, "seq": 0, "data": {"token": "secret"}},
                {"type": "step/start", "time": 1, "seq": 1, "data": {"step": 2}},
            ],
        )
        for stream in ["session-history", "history"]:
            path = f"/api/tasks/{tid}/{stream}"
            first = (await client.get(path + "?limit=1")).json()
            assert (
                first["has_more"] and first["next_after"] == 0 and not first["events"]
            )
            second = (await client.get(path + "?limit=1&after=0")).json()
            assert not second["has_more"] and second["events"][0]["data"] == {"step": 2}
            assert "secret" not in str(second)
