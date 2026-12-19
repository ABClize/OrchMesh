import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import seed

from orchmesh.storage import (
    Artifact,
    Conversation,
    Operation,
    PendingAction,
    Task,
    User,
    now_utc,
)


async def promote(app, client):
    uid = uuid.UUID((await client.get("/api/me")).json()["id"])
    async with app.state.db.sessions.begin() as session:
        (await session.get(User, uid)).is_superuser = True


async def test_deletion_requires_admin_valid_roots_and_atomic_batch(app):
    admin, owner = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(admin), aclosing(owner):
        _, root, child = await seed(app, owner)
        url = f"/api/admin/tasks/{root}"
        assert (await owner.delete(url)).status_code == 403
        assert (
            await owner.post("/api/admin/tasks/delete", json={"task_ids": [root]})
        ).status_code == 403
        await promote(app, admin)
        assert (
            await admin.post("/api/admin/tasks/delete", json={"task_ids": []})
        ).status_code == 422
        assert (
            await admin.post("/api/admin/tasks/delete", json={"task_ids": [root] * 51})
        ).status_code == 422
        assert (await admin.delete(f"/api/admin/tasks/{child}")).status_code == 409
        response = await admin.post(
            "/api/admin/tasks/delete", json={"task_ids": [root, "missing"]}
        )
        assert response.status_code == 404
        response = await admin.post(
            "/api/admin/tasks/delete", json={"task_ids": [root, child]}
        )
        assert response.status_code == 409
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, root)).admin_hidden_at is None
            assert (await session.get(Task, child)).admin_hidden_at is None


@pytest.mark.parametrize("status", ["accepted", "running", "waiting"])
async def test_active_descendant_blocks_whole_batch_even_when_filtered_out(app, status):
    admin = await authenticated(app)
    async with aclosing(admin):
        await promote(app, admin)
        _, root, child = await seed(app, admin)
        _, other, _ = await seed(app, admin)
        async with app.state.db.sessions.begin() as session:
            row = await session.get(Task, child)
            row.outcome = row.resolution = row.finished_at = None
            if status == "accepted":
                row.started_at = None
            if status == "waiting":
                row.pause_id = "pending"
            assert row.status == status
        rows = (await admin.get("/api/admin/tasks?kind=root&status=succeeded")).json()[
            "items"
        ]
        row = next(row for row in rows if row["id"] == root)
        assert row["can_delete"] is False
        assert row["delete_block_reason"]
        response = await admin.post(
            "/api/admin/tasks/delete", json={"task_ids": [other, root]}
        )
        assert response.status_code == 409
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, other)).admin_hidden_at is None
        assert (await admin.delete(f"/api/admin/tasks/{child}")).status_code == 409


async def test_terminal_task_with_attached_worker_cannot_be_removed(app):
    admin = await authenticated(app)
    async with aclosing(admin):
        await promote(app, admin)
        _, root, child = await seed(app, admin)
        app.state.manager.active_runs.add(child)
        try:
            assert (await admin.delete(f"/api/admin/tasks/{root}")).status_code == 409
            rows = (await admin.get("/api/admin/tasks")).json()["items"]
            assert not any(row["can_delete"] for row in rows)
        finally:
            app.state.manager.active_runs.clear()


async def test_remove_tree_preserves_history_files_and_request_identity(
    app,
):
    admin, owner = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(admin), aclosing(owner):
        await promote(app, admin)
        cid, root, child = await seed(app, owner)
        _, unrelated, _ = await seed(app, admin)
        owner_id = uuid.UUID((await owner.get("/api/me")).json()["id"])
        directory = app.state.manager.settings.data_dir / "artifacts" / "delivery"
        directory.mkdir(parents=True)
        file = directory / "report.txt"
        file.write_text("saved delivery")
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, root)
            task.resolution = {"summary": "saved result"}
            session.add(
                Artifact(
                    id="delivery",
                    owner_id=owner_id,
                    task_id=root,
                    conversation_id=cid,
                    name="report.txt",
                    path=str(file),
                    digest="digest",
                    size=14,
                )
            )
            session.add(
                Operation(
                    task_id=root,
                    operation_id="receipt",
                    tool="present",
                    writer_epoch=1,
                    input_ref="digest",
                    receipt={"result": {"saved": True}},
                )
            )
            session.add(
                PendingAction(
                    task_id=root,
                    pause_id="pause",
                    call_id="question",
                    kind="question",
                    payload={},
                    resolved_at=now_utc(),
                    resolution={"answer": {"saved": True}},
                )
            )
        before = (await owner.get(f"/api/conversations/{cid}")).json()
        response = await admin.delete(f"/api/admin/tasks/{root}")
        assert response.status_code == 200, response.text
        assert response.json() == {"deleted_tasks": 2}
        assert (await admin.get("/api/admin/tasks")).json()["total"] == 2
        assert (await admin.get("/api/admin/tasks?search=two@example.com")).json()[
            "total"
        ] == 0
        assert (await admin.get("/api/admin/tasks?offset=50")).json()["items"] == []
        overview = (await admin.get("/api/admin/overview")).json()
        assert overview["counts"]["tasks"] == 2
        assert overview["statuses"] == {"succeeded": 2}
        assert (await owner.get(f"/api/conversations/{cid}")).json() == before
        assert len((await owner.get(f"/api/conversations/{cid}/tasks")).json()) == 2
        assert (await owner.get(f"/api/tasks/{child}")).status_code == 200
        assert file.read_text() == "saved delivery"
        async with app.state.db.sessions() as session:
            for identifier in (root, child):
                assert (await session.get(Task, identifier)).admin_hidden_at
            assert (await session.get(Task, unrelated)).admin_hidden_at is None
            assert (await session.get(Task, root)).request_key == root
            for model, identifier in (
                (Conversation, cid),
                (Artifact, "delivery"),
                (Operation, (root, "receipt")),
                (PendingAction, (root, "pause", "question")),
            ):
                assert await session.get(model, identifier) is not None
        # A lost deletion response can be retried without reviving or duplicating tasks.
        retry = await admin.post(
            "/api/admin/tasks/delete", json={"task_ids": [root, root]}
        )
        assert retry.status_code == 200
        assert retry.json() == {"deleted_tasks": 0}
