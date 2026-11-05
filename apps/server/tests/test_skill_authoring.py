import base64
import shutil
import uuid
from contextlib import aclosing
from unittest.mock import Mock

import pytest
from conftest import authenticated
from sqlalchemy import select
from test_model_settings import admin
from test_models import profiles
from test_skills import bundle

from orchmesh.platform.skills import task_skills
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.tools import definitions, invoke
from orchmesh.storage import (
    Conversation,
    Skill,
    SkillDraft,
    SkillPublication,
    Task,
)


def content(body="PRIVATE_V1", name="authoring-proof"):
    return f"---\nname: {name}\ndescription: Skill review acceptance\n---\n{body}\n"


async def create(client, body="PRIVATE_V1", name="authoring-proof"):
    result = await client.post(
        "/api/skill-authoring/drafts",
        json={
            "content": content(body, name),
            "request_id": str(uuid.uuid4()),
        },
    )
    assert result.status_code == 200, result.text
    return result.json()


async def submit(client, draft, request_id=None):
    result = await client.post(
        f"/api/skill-authoring/drafts/{draft['id']}/submit",
        json={
            "version": draft["version"],
            "request_id": request_id or str(uuid.uuid4()),
        },
    )
    assert result.status_code == 200, result.text
    return result.json()


async def test_private_ownership_frozen_submissions_review_and_retry(app, tmp_path):
    reviewer, _ = await admin(app)
    author = await authenticated(app, "two@example.com")
    async with aclosing(reviewer), aclosing(author):
        d = await create(author)
        path = f"/api/skill-authoring/drafts/{d['id']}"
        assert (await reviewer.get("/api/skill-authoring/drafts")).json() == []
        assert (await author.get("/api/skills")).json() == []
        # A third ordinary account cannot inspect or change private data.
        from conftest import PASSWORD

        from orchmesh.accounts import UserCreate, create_account

        async with app.state.db.sessions() as s:
            await create_account(
                s, UserCreate(email="third@example.com", password=PASSWORD)
            )
        third = await authenticated(app, "third@example.com")
        async with aclosing(third):
            assert (await third.get(path)).status_code == 404
            assert (
                await third.put(
                    path + "/file",
                    json={"version": 1, "path": "SKILL.md", "content": content()},
                )
            ).status_code == 404
            assert (
                await third.post(
                    path + "/trial", json={"version": 1, "request_id": "stolen"}
                )
            ).status_code == 404
            assert (
                await third.post(
                    path + "/submit", json={"version": 1, "request_id": "stolen"}
                )
            ).status_code == 404
        frozen = await submit(author, d, "retry")
        sub = f"/api/skill-authoring/submissions/{frozen['id']}"
        assert (await author.get("/api/skill-authoring/submissions")).status_code == 403
        assert (
            await author.post(sub + "/review", json={"decision": "approve"})
        ).status_code == 403
        assert (
            await reviewer.post(sub + "/review", json={"decision": "reject"})
        ).status_code == 422
        changed = (
            await author.put(
                path + "/file",
                json={
                    "version": 1,
                    "path": "SKILL.md",
                    "content": content("PRIVATE_V2"),
                },
            )
        ).json()
        assert changed["version"] == 2
        assert (
            base64.b64decode(
                (await reviewer.get(sub)).json()["files"]["SKILL.md"]
            ).decode()
            == content()
        )
        assert (
            await author.post(
                path + "/submit", json={"version": 2, "request_id": "blocked"}
            )
        ).status_code == 409
        assert (await submit(author, d, "retry"))["id"] == frozen["id"]
        assert (
            await author.put(
                path + "/file",
                json={"version": 1, "path": "SKILL.md", "content": content("stale")},
            )
        ).status_code == 409
        approved = await reviewer.post(sub + "/review", json={"decision": "approve"})
        assert approved.status_code == 200, approved.text
        public_id = approved.json()["published_skill_id"]
        assert (
            await reviewer.post(sub + "/review", json={"decision": "approve"})
        ).json() == approved.json()
        assert (
            await reviewer.post(
                sub + "/review", json={"decision": "reject", "reason": "late"}
            )
        ).status_code == 409
        published = (await author.get(f"/api/skills/{public_id}")).json()
        assert published["revision"] == d["revision"]
        assert (
            await author.get(f"/api/skills/{public_id}?revision={changed['revision']}")
        ).status_code == 404
        assert (
            await author.post(
                "/api/agents",
                json={
                    "name": "Forged private revision",
                    "instructions": "no",
                    "skills": [{"id": public_id, "revision": changed["revision"]}],
                },
            )
        ).status_code == 422
        # Normal bindings freeze the public revision and cannot follow later edits.
        app.state.manager.settings.models = profiles()
        app.state.manager.client = Mock()
        agent = (
            await author.post(
                "/api/agents",
                json={
                    "name": "Frozen skill",
                    "instructions": "use",
                    "skills": [{"id": public_id, "revision": d["revision"]}],
                },
            )
        ).json()
        cid = (
            await author.post(
                "/api/conversations", json={"agent_id": "draft:" + agent["id"]}
            )
        ).json()["id"]
        owner_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        tid = await app.state.manager.admit(owner_id, cid, "proof", "public-task")
        update = await submit(author, changed)
        update_path = f"/api/skill-authoring/submissions/{update['id']}"
        assert (
            await reviewer.post(
                update_path + "/review",
                json={"decision": "reject", "reason": "请补充示例"},
            )
        ).status_code == 200
        rejected = (await author.get(path)).json()
        assert rejected["submissions"][0]["reason"] == "请补充示例"
        fixed = (
            await author.put(
                path + "/file",
                json={
                    "version": 2,
                    "path": "references/example.md",
                    "content": "actual example",
                },
            )
        ).json()
        resubmitted = await submit(author, fixed)
        again = await reviewer.post(
            f"/api/skill-authoring/submissions/{resubmitted['id']}/review",
            json={"decision": "approve"},
        )
        assert again.status_code == 200, again.text
        assert again.json()["published_skill_id"] == public_id
        async with app.state.db.sessions() as s:
            task = await s.get(Task, tid)
            assert task.definition["skills"][0]["revision"] == d["revision"]
            loaded = await task_skills(
                s, task.definition["skills"], tmp_path / "historical"
            )
            assert loaded[0]["content"] == "PRIVATE_V1"
            assert len(list(await s.scalars(select(Skill)))) == 1
            assert len(list(await s.scalars(select(SkillPublication)))) == 2


async def test_withdraw_resubmit_name_conflict_and_update_conflict(app):
    reviewer, _ = await admin(app)
    author = await authenticated(app, "two@example.com")
    async with aclosing(reviewer), aclosing(author):
        d = await create(author)
        first = await submit(author, d)
        sub = f"/api/skill-authoring/submissions/{first['id']}"
        for _ in range(2):
            assert (await author.post(sub + "/withdraw")).status_code == 200
        assert (
            await reviewer.post(sub + "/review", json={"decision": "approve"})
        ).status_code == 409
        second = await submit(author, d)
        assert second["id"] != first["id"]
        accepted = (
            await reviewer.post(
                f"/api/skill-authoring/submissions/{second['id']}/review",
                json={"decision": "approve"},
            )
        ).json()
        public_id = accepted["published_skill_id"]
        duplicate = await create(reviewer, "Other author")
        collision = await submit(reviewer, duplicate)
        assert (
            await reviewer.post(
                f"/api/skill-authoring/submissions/{collision['id']}/review",
                json={"decision": "approve"},
            )
        ).status_code == 409
        path = f"/api/skill-authoring/drafts/{d['id']}"
        changed = (
            await author.put(
                path + "/file",
                json={"version": 1, "path": "SKILL.md", "content": content("V2")},
            )
        ).json()
        pending = await submit(author, changed)
        current = (await reviewer.get(f"/api/skills/{public_id}")).json()
        assert (
            await reviewer.put(
                f"/api/skills/{public_id}/file",
                json={
                    "revision": current["revision"],
                    "path": "SKILL.md",
                    "content": content("ADMIN_CHANGE"),
                },
            )
        ).status_code == 200
        conflicting = await reviewer.post(
            f"/api/skill-authoring/submissions/{pending['id']}/review",
            json={"decision": "approve"},
        )
        assert conflicting.status_code == 409
        # Conflict leaves pending snapshot intact; reviewer can return it.
        assert (
            await author.get(f"/api/skill-authoring/submissions/{pending['id']}")
        ).json()["status"] == "pending"
        assert (
            await reviewer.post(
                f"/api/skill-authoring/submissions/{pending['id']}/review",
                json={"decision": "reject", "reason": "公开版本已改动"},
            )
        ).status_code == 200
        new = await submit(author, changed)
        assert (
            await reviewer.post(
                f"/api/skill-authoring/submissions/{new['id']}/review",
                json={"decision": "approve"},
            )
        ).status_code == 200


async def test_removed_private_trial_endpoint_does_not_create_empty_conversation(app):
    author = await authenticated(app)
    async with aclosing(author):
        draft = await create(author)
        before = (await author.get("/api/conversations")).json()
        result = await author.post(
            f"/api/skill-authoring/drafts/{draft['id']}/trial",
            json={"version": draft["version"], "request_id": "removed-trial"},
        )
        assert result.status_code == 404
        assert (await author.get("/api/conversations")).json() == before


async def test_existing_private_trial_keeps_frozen_resources_and_history(app, tmp_path):
    author = await authenticated(app)
    async with aclosing(author):
        upload = await author.post(
            "/api/skill-authoring/upload", files={"file": ("proof.zip", bundle())}
        )
        assert upload.status_code == 200, upload.text
        d = upload.json()
        owner_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        cid = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(
                Conversation(
                    id=cid,
                    user_id=owner_id,
                    title="Existing private skill history",
                    skill_trial={
                        "draft_id": d["id"],
                        "revision": d["revision"],
                        "version": d["version"],
                    },
                )
            )
        await author.put(
            f"/api/skill-authoring/drafts/{d['id']}/file",
            json={"version": 1, "path": "scripts/proof.py", "content": "CHANGED"},
        )
        app.state.manager.settings.models = profiles()
        app.state.manager.client = Mock()
        tid = await app.state.manager.admit(
            owner_id, cid, "Use the frozen skill", "existing-history"
        )
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
            assert task.definition["skills"][0]["revision"] == d["revision"]
            await task_skills(session, task.definition["skills"], tmp_path / "trial")
            assert (
                tmp_path / "trial/skills/business-proof/scripts/proof.py"
            ).read_text() == 'print("SCRIPT_V1")'
        assert (await author.get("/api/skills")).json() == []
        detail = (await author.get(f"/api/skill-authoring/drafts/{d['id']}")).json()
        assert "trials" not in detail
        assert any(
            c["id"] == cid for c in (await author.get("/api/conversations")).json()
        )


async def test_tool_saves_actual_bundle_idempotently_and_survives_workspace_removal(
    app,
    monkeypatch,
):
    author = await authenticated(app)
    manager = app.state.manager
    manager.settings.models = profiles()
    manager.client = Mock()
    async with aclosing(author):
        owner = uuid.UUID((await author.get("/api/me")).json()["id"])
        cid = (await author.post("/api/conversations", json={})).json()["id"]
        tid = await manager.admit(owner, cid, "Create skill", "create-skill")
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            task.sandbox = True
        folder = manager.sandboxes.root(tid) / "work" / "proof"
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(content())
        (folder / "assets").mkdir()
        (folder / "assets/raw.bin").write_bytes(b"\x00\xff\x80")
        from orchmesh.workspace_access import read_tree

        async def export_directory(task_id, relative, limit):
            assert task_id == tid
            return read_tree(manager.sandboxes.root(tid) / "work", relative, limit)

        monkeypatch.setattr(manager.sandboxes, "read_directory", export_directory)
        result = await invoke(
            manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "save"
        )
        preview = await invoke(
            manager, task, "inspect_skill", {"id": result["draft_id"]}, "preview"
        )
        assert preview["version"] == result["version"]
        with pytest.raises(PlatformToolError) as missing_version:
            await invoke(
                manager,
                task,
                "save_skill_draft",
                {"path": "/workspace/proof", "id": result["draft_id"]},
                "no-version",
            )
        assert missing_version.value.code == "SKILL_DRAFT_VERSION_REQUIRED"
        (folder / "SKILL.md").write_text(content("UPDATED"))
        updated = await invoke(
            manager,
            task,
            "save_skill_draft",
            {
                "path": "/workspace/proof",
                "id": result["draft_id"],
                "version": preview["version"],
            },
            "update",
        )
        assert updated["version"] == preview["version"] + 1
        with pytest.raises(PlatformToolError) as conflict:
            await invoke(
                manager,
                task,
                "save_skill_draft",
                {
                    "path": "/workspace/proof",
                    "id": result["draft_id"],
                    "version": preview["version"],
                },
                "stale-update",
            )
        assert conflict.value.code == "SKILL_DRAFT_CONFLICT"
        shutil.rmtree(folder)
        assert (
            await invoke(
                manager, task, "save_skill_draft", {"path": "/workspace/proof"}, "save"
            )
            == result
        )
        detail = (
            await author.get(f"/api/skill-authoring/drafts/{result['draft_id']}")
        ).json()
        assert base64.b64decode(detail["files"]["assets/raw.bin"]) == b"\x00\xff\x80"
        for path in ("/etc", "/workspace/../etc", "/workspace/missing"):
            with pytest.raises(ValueError):
                await invoke(manager, task, "save_skill_draft", {"path": path}, path)
        async with app.state.db.sessions() as session:
            assert len(list(await session.scalars(select(SkillDraft)))) == 1
            assert not list(await session.scalars(select(Skill)))
        assert "save_skill_draft" in {
            t["name"] for t in definitions(False, False, True)
        }
        assert "save_skill_draft" not in {t["name"] for t in definitions(True, True)}


def test_workspace_package_rejects_symlinks_hardlinks_and_special_files(tmp_path):
    from orchmesh.workspace_access import read_tree

    source = tmp_path / "source"
    source.mkdir()
    (source / "SKILL.md").write_text(content())
    (source / "leak").symlink_to("/etc/passwd")
    with pytest.raises(OSError):
        read_tree(tmp_path, "source", 1024)
    (source / "leak").unlink()
    import os

    os.link(source / "SKILL.md", source / "hardlink")
    with pytest.raises(ValueError, match="regular"):
        read_tree(tmp_path, "source", 1024)
    (source / "hardlink").unlink()
    os.mkfifo(source / "pipe")
    with pytest.raises(ValueError, match="regular"):
        read_tree(tmp_path, "source", 1024)


async def test_review_migration_preserves_old_catalog_and_public_history(tmp_path):
    import json
    import sqlite3

    from test_default_skills import alembic

    from orchmesh.config import Settings

    path = tmp_path / "migration.sqlite3"
    with sqlite3.connect(path) as c:
        c.executescript("""
        CREATE TABLE skill (id VARCHAR(64) PRIMARY KEY,
          name VARCHAR(128) UNIQUE NOT NULL,
          description TEXT NOT NULL, source TEXT NOT NULL,
          revision VARCHAR(64) NOT NULL,
          enabled BOOLEAN NOT NULL);
        CREATE TABLE skill_revision (id VARCHAR(64) PRIMARY KEY,
          definition JSON NOT NULL, files JSON NOT NULL);
        CREATE TABLE conversation (id VARCHAR(128) PRIMARY KEY, title VARCHAR NOT NULL);
        CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);
        INSERT INTO alembic_version VALUES ('h20261104_skill_creator');
        INSERT INTO skill VALUES ('old-id','old-proof','preserve','upload','r2',0);
        INSERT INTO conversation VALUES ('old-chat','preserve history');
        """)
        for revision in ("r1", "r2"):
            c.execute(
                "INSERT INTO skill_revision VALUES (?,?,?)",
                (
                    revision,
                    json.dumps({"name": "old-proof"}),
                    json.dumps({"SKILL.md": "cHJlc2VydmU="}),
                ),
            )
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        ORCHMESH_DATABASE_URL=f"sqlite+aiosqlite:///{path}",
    )
    # Pin the migration under test; later catalog seeds have separate coverage.
    await alembic(settings, "upgrade", "i20261104_skill_review")
    await alembic(settings, "upgrade", "i20261104_skill_review")
    with sqlite3.connect(path) as c:
        assert c.execute(
            "SELECT id,name,revision,enabled,author_id FROM skill"
        ).fetchall() == [("old-id", "old-proof", "r2", 0, None)]
        assert c.execute(
            "SELECT * FROM skill_publication ORDER BY revision"
        ).fetchall() == [("old-id", "r1"), ("old-id", "r2")]
        assert c.execute(
            "SELECT id,title,skill_trial FROM conversation"
        ).fetchall() == [("old-chat", "preserve history", None)]
        assert c.execute("SELECT count(*) FROM skill_draft").fetchone() == (0,)
        assert c.execute("SELECT count(*) FROM skill_submission").fetchone() == (0,)
