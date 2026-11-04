import uuid
from contextlib import aclosing
from unittest.mock import Mock

from conftest import authenticated
from sqlalchemy import text
from test_default_skills import alembic
from test_model_settings import admin
from test_models import profiles
from test_skill_authoring import content, create, submit

from orchmesh.config import Settings
from orchmesh.platform.skills import task_skills
from orchmesh.storage import Base, Database, Skill, SkillDraft, SkillRevision, Task


async def test_owner_deletion_withdraws_pending_review_and_preserves_task_snapshot(
    app, tmp_path
):
    reviewer, _ = await admin(app)
    author = await authenticated(app, "two@example.com")
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(reviewer), aclosing(author):
        draft = await create(author)
        pending = await submit(author, draft)
        path = f"/api/skill-authoring/drafts/{draft['id']}"
        assert (await reviewer.delete(path, params={"version": 1})).status_code == 404
        assert (await author.delete(path, params={"version": 99})).status_code == 409
        cid = (await author.post("/api/conversations")).json()["id"]
        task = await author.post(
            f"/api/conversations/{cid}/runs",
            json={
                "text": "/authoring-proof use it",
                "request_id": "before-delete",
                "skills": [
                    {"id": draft["id"], "revision": draft["revision"], "kind": "draft"}
                ],
            },
        )
        assert task.status_code == 202, task.text
        for _ in range(2):
            result = await author.delete(path, params={"version": 1})
            assert result.status_code == 200, result.text
        assert (await author.get(path)).status_code == 404
        assert (await author.get("/api/skill-authoring/drafts")).json() == []
        assert (await author.get("/api/capabilities")).json()["skills"] == []
        assert (
            await author.put(
                path + "/file",
                json={"version": 1, "path": "SKILL.md", "content": content()},
            )
        ).status_code == 404
        assert (
            await author.post(
                path + "/submit", json={"version": 1, "request_id": "deleted"}
            )
        ).status_code == 404
        review_path = f"/api/skill-authoring/submissions/{pending['id']}"
        audit = (await reviewer.get(review_path)).json()
        assert audit["status"] == "withdrawn" and audit["files"]["SKILL.md"]
        assert (
            await reviewer.post(review_path + "/review", json={"decision": "approve"})
        ).status_code == 409
        assert (await reviewer.get("/api/skill-authoring/submissions")).json() == []
        other_cid = (await author.post("/api/conversations")).json()["id"]
        forged = await author.post(
            f"/api/conversations/{other_cid}/runs",
            json={
                "text": "/authoring-proof use it",
                "request_id": "deleted-forged",
                "skills": [
                    {"id": draft["id"], "revision": draft["revision"], "kind": "draft"}
                ],
            },
        )
        assert forged.status_code == 404
        async with app.state.db.sessions() as session:
            item = await session.get(SkillDraft, draft["id"])
            assert item.deleted_at and item.pending_id is None
            saved = await session.get(Task, task.json()["id"])
            loaded = await task_skills(
                session, saved.definition["skills"], tmp_path / "retained"
            )
            assert "PRIVATE_V1" in loaded[0]["content"]


async def test_deleting_created_skill_keeps_approved_public_entry_and_installations(
    app,
):
    reviewer, _ = await admin(app)
    author = await authenticated(app, "two@example.com")
    async with aclosing(reviewer), aclosing(author):
        draft = await create(author)
        submission = await submit(author, draft)
        approved = (
            await reviewer.post(
                f"/api/skill-authoring/submissions/{submission['id']}/review",
                json={"decision": "approve"},
            )
        ).json()
        public_id = approved["published_skill_id"]
        await reviewer.put(f"/api/skill-installations/{public_id}")
        assert (
            await author.delete(f"/api/skill-authoring/drafts/{draft['id']}?version=1")
        ).status_code == 200
        assert (await author.get(f"/api/skills/{public_id}")).status_code == 200
        assert (await reviewer.get("/api/skill-installations")).json()[0][
            "id"
        ] == public_id
        async with app.state.db.sessions() as session:
            assert await session.get(Skill, public_id)
            assert await session.get(SkillRevision, draft["revision"])


async def test_create_retries_cannot_resurrect_deleted_skill(app):
    author = await authenticated(app)
    async with aclosing(author):
        body = {"content": content(), "request_id": "stable-create"}
        draft = (await author.post("/api/skill-authoring/drafts", json=body)).json()
        await author.delete(f"/api/skill-authoring/drafts/{draft['id']}?version=1")
        retry = await author.post("/api/skill-authoring/drafts", json=body)
        assert retry.status_code == 409 and "已删除" in retry.json()["detail"]
        replacement = await author.post(
            "/api/skill-authoring/drafts", json={**body, "request_id": "new-create"}
        )
        assert (
            replacement.status_code == 200 and replacement.json()["id"] != draft["id"]
        )


async def test_draft_deletion_migration_preserves_existing_rows(tmp_path):
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        ORCHMESH_DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'migration.sqlite3'}",
    )
    db = Database(settings)
    try:
        async with db.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with db.sessions.begin() as session:
            session.add(
                SkillDraft(
                    id="retained", owner_id=uuid.uuid4(), revision="frozen", version=3
                )
            )
        async with db.engine.begin() as connection:
            await connection.execute(
                text("ALTER TABLE skill_draft DROP COLUMN deleted_at")
            )
        await alembic(settings, "stamp", "k20261104_skill_installs")
        await alembic(settings, "upgrade", "l20261104_skill_draft_delete")
        await alembic(settings, "upgrade", "l20261104_skill_draft_delete")
        async with db.sessions() as session:
            saved = await session.get(SkillDraft, "retained")
            assert saved.version == 3 and saved.revision == "frozen"
            assert saved.deleted_at is None
    finally:
        await db.engine.dispose()
