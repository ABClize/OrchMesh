"""Admin Session grouping stays independent from filtered Task pagination."""

import uuid
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

from conftest import authenticated
from test_admin_task_deletion import promote

from orchmesh.storage import Conversation, Task


def task(identifier, owner, conversation, native=None, **attributes):
    values = {
        "id": identifier,
        "request_id": identifier,
        "root_id": identifier,
        "owner_id": owner,
        "conversation_id": conversation,
        "session_id": native,
        "definition": {"name": "Session test Agent"},
        "prompt": "Prompt " + identifier,
        "status": "completed",
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    values.update(attributes)
    return Task(**values)


async def identity(client):
    return uuid.UUID((await client.get("/api/me")).json()["id"])


async def get(client, path, **params):
    response = await client.get("/api/admin/" + path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_admin_session_groups_require_admin_and_paginate_whole_sessions(app):
    admin, member = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(admin), aclosing(member):
        assert (await member.get("/api/admin/task-sessions")).status_code == 403
        await promote(app, admin)
        owner = await identity(admin)
        now = datetime.now(UTC)
        cid = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(Conversation(id=cid, user_id=owner, title="Many turns"))
            for index in range(51):
                session.add(
                    task(
                        f"large-{index:03}",
                        owner,
                        cid,
                        "large-native-session",
                        session_start_seq=index * 10,
                        created_at=(now + timedelta(seconds=index)).isoformat(),
                    )
                )
            for index in range(52):
                session.add(
                    task(
                        f"single-{index:03}",
                        owner,
                        cid,
                        f"single-native-{index:03}",
                        created_at=(now - timedelta(seconds=index + 1)).isoformat(),
                    )
                )
        first = await get(admin, "task-sessions")
        second = await get(admin, "task-sessions", offset=50)
        assert first["total"] == second["total"] == 53
        assert first["task_total"] == second["task_total"] == 103
        assert len(first["items"]) == 50 and len(second["items"]) == 3
        assert first["items"][0]["session_id"] == "large-native-session"
        assert first["items"][0]["task_count"] == 51
        assert first["items"][0]["anchor_task_id"] == "large-000"
        assert first["items"][0]["statuses"] == {"completed": 51}
        first_keys = [item["key"] for item in first["items"]]
        second_keys = [item["key"] for item in second["items"]]
        assert not set(first_keys) & set(second_keys)
        assert len(set(first_keys + second_keys)) == 53
        repeat = await get(admin, "task-sessions")
        assert [item["key"] for item in repeat["items"]] == first_keys
        assert (await get(admin, "task-sessions", offset=100))["items"] == []
        scoped = await get(
            admin,
            "tasks",
            session_id="large-native-session",
            legacy_session="false",
            conversation_id=cid,
        )
        assert scoped["total"] == 51 and len(scoped["items"]) == 50
        # The original flat endpoint keeps its Task pagination and default order.
        assert scoped["items"][0]["id"] == "large-050"
        assert len((await get(admin, "tasks", offset=100))["items"]) == 3


async def test_session_keys_isolate_native_legacy_owners_conversations_and_children(
    app,
):
    admin, member = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(admin), aclosing(member):
        await promote(app, admin)
        one, two = await identity(admin), await identity(member)
        cids = [str(uuid.uuid4()) for _ in range(3)]
        async with app.state.db.sessions.begin() as session:
            for cid, owner in zip(cids, (one, one, two), strict=True):
                session.add(Conversation(id=cid, user_id=owner, title=cid))
            session.add_all(
                [
                    task("native-first", one, cids[0], "collision"),
                    task("native-followup", one, cids[0], "collision"),
                    task("other-conversation", one, cids[1], "collision"),
                    task("other-owner", two, cids[2], "collision"),
                    task("other-owner-same-conversation", two, cids[0], "collision"),
                    task("collision", one, cids[0]),
                    task("legacy-second", one, cids[0]),
                    task(
                        "child",
                        one,
                        cids[0],
                        "child-session",
                        parent_id="native-first",
                        root_id="native-first",
                    ),
                ]
            )
        groups = await get(admin, "task-sessions")
        assert groups["total"] == 7 and groups["task_total"] == 8
        assert len({item["key"] for item in groups["items"]}) == 7
        assert [item["key"] for item in groups["items"]] == [
            item["key"] for item in (await get(admin, "task-sessions"))["items"]
        ]
        main = next(
            item
            for item in groups["items"]
            if item["owner_id"] == str(one)
            and item["conversation_id"] == cids[0]
            and not item["legacy"]
            and item["kind"] == "root"
        )
        assert main["task_count"] == 2
        legacy = [item for item in groups["items"] if item["legacy"]]
        assert {item["session_id"] for item in legacy} == {"collision", "legacy-second"}
        assert all(item["task_count"] == 1 for item in legacy)
        child = next(item for item in groups["items"] if item["kind"] == "child")
        assert child["parent_id"] == "native-first" and child["task_count"] == 1
        native_rows = await get(
            admin,
            "tasks",
            session_id="collision",
            legacy_session="false",
            owner_id=str(one),
            conversation_id=cids[0],
            kind="root",
        )
        assert {item["id"] for item in native_rows["items"]} == {
            "native-first",
            "native-followup",
        }
        assert all(item["session_key"] == main["key"] for item in native_rows["items"])
        old_rows = await get(
            admin, "tasks", session_id="collision", legacy_session="true"
        )
        assert [item["id"] for item in old_rows["items"]] == ["collision"]


async def test_session_filters_count_matching_tasks_before_group_pagination(app):
    admin, member = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(admin), aclosing(member):
        await promote(app, admin)
        one, two = await identity(admin), await identity(member)
        now = datetime.now(UTC)
        cid = str(uuid.uuid4())
        recent = (now - timedelta(hours=1)).isoformat()
        async with app.state.db.sessions.begin() as session:
            session.add(Conversation(id=cid, user_id=one, title="Filtered sessions"))
            for identifier, native, overrides in (
                ("match-a1", "a", {}),
                ("match-a2", "a", {}),
                ("same-session-other-status", "a", {"status": "completed"}),
                ("match-b", "b", {"agent_id": "draft:target"}),
                ("other-owner", "c", {"owner_id": two}),
                (
                    "too-old",
                    "d",
                    {"created_at": (now - timedelta(days=40)).isoformat()},
                ),
                ("other-agent", "e", {"agent_id": "unrelated"}),
                ("child-only", "f", {"parent_id": "match-a1", "root_id": "match-a1"}),
                ("tombstone", "g", {"admin_deleted_at": recent}),
            ):
                values = {
                    "status": "failed",
                    "prompt": "needle " + identifier,
                    "agent_id": "target",
                    "created_at": recent,
                }
                values.update(overrides)
                session.add(
                    task(identifier, values.pop("owner_id", one), cid, native, **values)
                )
        params = {
            "search": "needle",
            "status": "failed",
            "period": "7",
            "kind": "root",
            "owner_id": str(one),
            "agent_id": "target",
        }
        groups = await get(admin, "task-sessions", **params)
        assert groups["total"] == 2 and groups["task_total"] == 3
        assert {item["session_id"]: item["task_count"] for item in groups["items"]} == {
            "a": 2,
            "b": 1,
        }
        assert all(
            item["statuses"] == {"failed": item["task_count"]}
            for item in groups["items"]
        )
        after_page = await get(admin, "task-sessions", offset=50, **params)
        assert after_page["items"] == []
        assert after_page["total"] == 2 and after_page["task_total"] == 3
        flat = await get(admin, "tasks", **params)
        assert flat["total"] == 3
        app.state.manager.live["match-a2"] = object()
        try:
            attached = await get(admin, "task-sessions", worker="attached", **params)
            assert attached["total"] == attached["task_total"] == 1
            assert attached["items"][0]["session_id"] == "a"
        finally:
            app.state.manager.live.clear()


async def test_deleted_conversation_and_owner_fallback_do_not_borrow_foreign_title(app):
    admin, member = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(admin), aclosing(member):
        await promote(app, admin)
        one, two = await identity(admin), await identity(member)
        archived, foreign, removed = [str(uuid.uuid4()) for _ in range(3)]
        missing_owner = uuid.uuid4()
        async with app.state.db.sessions.begin() as session:
            session.add_all(
                [
                    Conversation(
                        id=archived, user_id=two, title="Archived title", archived=True
                    ),
                    Conversation(
                        id=foreign, user_id=one, title="PRIVATE_FOREIGN_TITLE"
                    ),
                    task("archived", two, archived, "archived-session"),
                    task("removed", two, removed, "removed-session"),
                    task("wrong-owner-binding", two, foreign, "mismatched-session"),
                    task(
                        "deleted-owner",
                        missing_owner,
                        "no-conversation",
                        "orphan-session",
                    ),
                ]
            )
        groups = await get(admin, "task-sessions")
        by_session = {item["session_id"]: item for item in groups["items"]}
        assert by_session["archived-session"]["title"] == "Archived title"
        assert "PRIVATE_FOREIGN_TITLE" not in str(groups)
        assert by_session["removed-session"]["conversation_id"] == removed
        assert by_session["removed-session"]["title"] == "来源会话已移除"
        assert by_session["mismatched-session"]["title"] == "来源会话已移除"
        assert by_session["orphan-session"]["owner_id"] == str(missing_owner)
        assert by_session["orphan-session"]["owner"] == "已删除账户"
        assert (await get(admin, "task-sessions", search="PRIVATE_FOREIGN_TITLE"))[
            "total"
        ] == 0
        assert (await get(admin, "tasks", search="PRIVATE_FOREIGN_TITLE"))["total"] == 0
        flat = await get(admin, "tasks", session_id="mismatched-session")
        assert flat["items"][0]["title"] == "Prompt wrong-owner-binding"


async def test_tombstones_are_hidden_but_filtered_busy_children_block_root_deletion(
    app,
):
    admin = await authenticated(app)
    async with aclosing(admin):
        await promote(app, admin)
        owner = await identity(admin)
        cid = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(Conversation(id=cid, user_id=owner, title="Busy tree"))
            session.add_all(
                [
                    task("root", owner, cid, "root-session"),
                    task(
                        "hidden-sibling",
                        owner,
                        cid,
                        "root-session",
                        admin_deleted_at="hidden",
                    ),
                    task(
                        "hidden-group",
                        owner,
                        cid,
                        "hidden-session",
                        admin_deleted_at="hidden",
                    ),
                    task(
                        "busy-child",
                        owner,
                        cid,
                        "child-session",
                        parent_id="root",
                        root_id="root",
                        status="waiting",
                    ),
                ]
            )
        groups = await get(admin, "task-sessions", kind="root", status="completed")
        assert groups["total"] == groups["task_total"] == 1
        assert groups["items"][0]["session_id"] == "root-session"
        assert groups["items"][0]["statuses"] == {"completed": 1}
        roots = await get(admin, "tasks", kind="root", status="completed")
        assert [item["id"] for item in roots["items"]] == ["root"]
        assert not roots["items"][0]["can_delete"]
        assert roots["items"][0]["delete_block_reason"]
        assert (await admin.delete("/api/admin/tasks/root")).status_code == 409
        async with app.state.db.sessions.begin() as session:
            (await session.get(Task, "busy-child")).status = "completed"
        app.state.manager.live["busy-child"] = object()
        try:
            roots = await get(admin, "tasks", kind="root")
            assert not roots["items"][0]["can_delete"]
        finally:
            app.state.manager.live.clear()
        assert (await get(admin, "tasks", kind="root"))["items"][0]["can_delete"]


async def test_scoped_oldest_rows_keep_creation_and_native_boundary_order(app):
    admin = await authenticated(app)
    async with aclosing(admin):
        await promote(app, admin)
        owner = await identity(admin)
        cid = str(uuid.uuid4())
        early, tied, late = (
            "2026-01-01T00:00:00+00:00",
            "2026-01-01T00:00:01+00:00",
            "2026-01-01T00:00:02+00:00",
        )
        async with app.state.db.sessions.begin() as session:
            session.add(Conversation(id=cid, user_id=owner, title="Chronology"))
            for identifier, created, start, status in (
                ("earliest", early, 100, "failed"),
                ("z-native-first", tied, 0, "stopped"),
                ("a-native-second", tied, 10, "failed"),
                ("unstarted", tied, None, "stopped"),
                ("latest", late, 20, "completed"),
            ):
                session.add(
                    task(
                        identifier,
                        owner,
                        cid,
                        "chronological-session",
                        created_at=created,
                        session_start_seq=start,
                        status=status,
                        finished_at="2026-12-31T00:00:00+00:00"
                        if identifier == "earliest"
                        else created,
                    )
                )
            session.add(
                task(
                    "newer-created-other-session",
                    owner,
                    cid,
                    "newer-created-session",
                    created_at="2026-06-01T00:00:00+00:00",
                )
            )
        params = {
            "session_id": "chronological-session",
            "legacy_session": "false",
            "conversation_id": cid,
            "order": "oldest",
        }
        ordered = await get(admin, "tasks", **params)
        expected = [
            "earliest",
            "z-native-first",
            "a-native-second",
            "unstarted",
            "latest",
        ]
        assert [item["id"] for item in ordered["items"]] == expected
        assert ordered["total"] == 5
        assert {item["status"] for item in ordered["items"]} == {
            "failed",
            "stopped",
            "completed",
        }
        assert all(
            item["prompt"] == "Prompt " + item["id"] for item in ordered["items"]
        )
        assert all(
            item["session_id"] == "chronological-session" and not item["legacy_session"]
            for item in ordered["items"]
        )
        async with app.state.db.sessions.begin() as session:
            (
                await session.get(Task, "earliest")
            ).finished_at = "2027-01-01T00:00:00+00:00"
        assert [
            item["id"] for item in (await get(admin, "tasks", **params))["items"]
        ] == expected
        group = (await get(admin, "task-sessions"))["items"][0]
        assert group["session_id"] == "chronological-session"
        assert group["first_at"] == early
        assert group["last_at"] == "2027-01-01T00:00:00+00:00"
        for path in (
            "tasks?order=invalid",
            "task-sessions?offset=-1",
            "task-sessions?period=invalid",
        ):
            assert (await admin.get("/api/admin/" + path)).status_code == 422


async def test_session_order_survives_filters_and_hidden_earlier_tasks(app):
    admin = await authenticated(app)
    async with aclosing(admin):
        await promote(app, admin)
        owner = await identity(admin)
        cid = str(uuid.uuid4())
        identifiers = ("ordinal-z-first", "ordinal-a-second", "ordinal-m-third")
        async with app.state.db.sessions.begin() as session:
            session.add(Conversation(id=cid, user_id=owner, title="Stable Task order"))
            for index, (identifier, status) in enumerate(
                zip(identifiers, ("completed", "failed", "stopped"), strict=True)
            ):
                session.add(
                    task(
                        identifier,
                        owner,
                        cid,
                        "ordinal-session",
                        status=status,
                        session_start_seq=index * 10,
                        prompt="unique-filter-match" if index == 1 else identifier,
                    )
                )
        scope = {
            "session_id": "ordinal-session",
            "legacy_session": "false",
            "conversation_id": cid,
            "owner_id": str(owner),
            "order": "oldest",
        }
        original = await get(admin, "tasks", **scope)
        assert [item["id"] for item in original["items"]] == list(identifiers)
        assert [item["session_order"] for item in original["items"]] == [1, 2, 3]
        filters = {"status": "failed", "search": "unique-filter-match"}
        matching = await get(admin, "tasks", **scope, **filters)
        assert matching["total"] == 1
        assert matching["items"][0]["id"] == identifiers[1]
        assert matching["items"][0]["session_order"] == 2
        async with app.state.db.sessions.begin() as session:
            (
                await session.get(Task, identifiers[0])
            ).admin_deleted_at = "2026-01-02T00:00:00+00:00"
        remaining = await get(admin, "tasks", **scope)
        assert remaining["total"] == 2
        assert [item["id"] for item in remaining["items"]] == list(identifiers[1:])
        assert [item["session_order"] for item in remaining["items"]] == [2, 3]
        filtered_again = await get(admin, "tasks", **scope, **filters)
        assert filtered_again["items"][0]["session_order"] == 2
