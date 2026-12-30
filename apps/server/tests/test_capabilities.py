import uuid
from contextlib import aclosing
from unittest.mock import Mock

from conftest import authenticated
from sqlalchemy import Select, event
from test_model_settings import admin
from test_models import profiles
from test_skill_authoring import content, create
from test_skills import bundle

from orchmesh.platform.mcp_config import decrypt, encrypt
from orchmesh.storage import (
    Conversation,
    McpServer,
    Skill,
    SkillDraft,
    SkillInstallation,
    SkillRevision,
    Task,
)


def seed_skill(session, owner, name, *, private=False, hidden=False, builtin=False):
    revision = f"revision-{name}"
    session.add(
        SkillRevision(
            id=revision,
            definition={
                "name": name,
                "description": "Useful",
                "content": "unrequested body",
                "invocation": {"userInvocable": not hidden},
            },
            files={"private.txt": "unrequested file"},
        )
    )
    if private:
        session.add(SkillDraft(id=name, owner_id=owner, revision=revision))
    else:
        session.add(
            Skill(
                id=name,
                name=name,
                revision=revision,
                description="Useful",
                source="upload",
                builtin=builtin,
            )
        )
        if not builtin:
            session.add(SkillInstallation(owner_id=owner, skill_id=name, name=name))
    return {"id": name, "revision": revision}


async def test_skill_menu_batches_metadata_and_filters_private_and_hidden_items(app):
    client, owner = await admin(app)
    async with aclosing(client):
        async with app.state.db.sessions.begin() as session:
            for i in range(60):
                seed_skill(session, owner, f"proof-{i}", private=i >= 40)
            seed_skill(session, owner, "hidden", hidden=True)
            seed_skill(session, owner, "hidden-draft", hidden=True, private=True)
            seed_skill(session, uuid.uuid4(), "foreign", private=True)
            session.add(
                SkillDraft(
                    id="published-copy", owner_id=owner, revision="revision-proof-1"
                )
            )
            session.add(
                Conversation(
                    id="trial",
                    user_id=owner,
                    skill_trial={
                        "draft_id": "proof-50",
                        "revision": "revision-proof-50",
                    },
                )
            )
        sql = []

        def observe(conn, statement, multiparams, params, execution_options):
            if isinstance(statement, Select) and "skill_revision" in str(statement):
                sql.append(statement)

        engine = app.state.db.engine.sync_engine
        event.listen(engine, "before_execute", observe)
        try:
            menu = (await client.get("/api/capabilities")).json()["skills"]
            assert {s["id"] for s in menu} == {f"proof-{i}" for i in range(60)}
            assert sum(s["kind"] == "draft" for s in menu) == 20
            assert 1 <= len(sql) <= 3
            trial = (
                await client.get("/api/capabilities?conversation_id=trial")
            ).json()["skills"]
            assert [s["id"] for s in trial] == ["proof-50"]
            assert trial[0]["category"] == "当前智能体"
            assert "unrequested" not in str([menu, trial])
            for statement in sql:
                for column in statement.selected_columns:
                    assert not column.shares_lineage(SkillRevision.files)
                    assert not column.shares_lineage(SkillRevision.definition)
        finally:
            event.remove(engine, "before_execute", observe)


async def test_typed_and_picker_skills_share_one_explicit_limit(app):
    client, owner = await admin(app)
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(client):
        async with app.state.db.sessions.begin() as session:
            seed_skill(session, owner, "implicit", builtin=True)
            skills = [seed_skill(session, owner, f"pick-{i}") for i in range(31)]
        cid = (await client.post("/api/conversations")).json()["id"]
        path = f"/api/conversations/{cid}/runs"
        allowed = " ".join(f"/pick-{i}" for i in range(30))
        for picked in ([], skills[:1], skills[:30]):
            rejected = await client.post(
                path, json={"text": allowed + " /pick-30", "skills": picked}
            )
            assert rejected.status_code == 422 and "30" in rejected.json()["detail"]
        accepted = await client.post(
            path, json={"text": allowed + " /pick-0 /unknown", "skills": skills[:1]}
        )
        assert accepted.status_code == 202, accepted.text
        async with app.state.db.sessions() as session:
            task = await session.get(Task, accepted.json()["id"])
            assert {s["id"] for s in task.definition["skills"]} == {
                "implicit",
                *(s["id"] for s in skills[:30]),
            }


async def test_same_name_private_drafts_need_an_explicit_picker_reference(app):
    client, _ = await admin(app)
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(client):
        one = await create(client, "First", "same-draft")
        await create(client, "Second", "same-draft")
        cid = (await client.post("/api/conversations")).json()["id"]
        path = f"/api/conversations/{cid}/runs"
        response = await client.post(path, json={"text": "/same-draft"})
        assert (
            response.status_code == 409 and "同名私有草稿" in response.json()["detail"]
        )
        picked = {"id": one["id"], "kind": "draft", "revision": one["revision"]}
        result = await client.post(
            path, json={"text": "/same-draft", "skills": [picked]}
        )
        assert result.status_code == 202, result.text
        async with app.state.db.sessions() as session:
            task = await session.get(Task, result.json()["id"])
            assert task.definition["skills"][0]["id"] == one["id"]


async def test_mcp_is_private_direct_settings_and_automatically_available(app):
    one = await authenticated(app)
    two = await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        created = await one.post(
            "/api/mcp",
            json={
                "url": "https://tools.example.com/mcp",
                "token": "private-token-never-in-logs",
            },
        )
        assert created.status_code == 200, created.text
        item = created.json()
        assert not item["enabled"] and item["has_credentials"]
        assert item["transport"] == "streamable-http"
        assert "revision" not in item and "draft" not in item
        assert "private-token" not in created.text
        assert (await two.get("/api/mcp")).json() == []
        for method, suffix, body in (
            ("PUT", "", {"url": "https://other.example.com/mcp"}),
            ("PUT", "/state", {"id": item["id"], "enabled": False}),
            ("POST", "/probe", {"id": item["id"]}),
        ):
            assert (
                await two.request(method, f"/api/mcp/{item['id']}{suffix}", json=body)
            ).status_code == 404
        assert (await two.delete(f"/api/mcp/{item['id']}")).status_code == 404
        await one.put(
            f"/api/mcp/{item['id']}/state", json={"id": item["id"], "enabled": True}
        )

        async with app.state.db.sessions() as s:
            stored = await s.get(McpServer, item["id"])
            assert "private-token" not in stored.encrypted_config
            configs = [decrypt(app.state.manager.settings, stored)]
            assert (
                configs[0]["headers"]["Authorization"]
                == "Bearer private-token-never-in-logs"
            )
            # Earlier address-only records remain usable without a data migration.
            legacy = decrypt(app.state.manager.settings, stored)
            legacy.pop("transport")
            stored.encrypted_config = encrypt(app.state.manager.settings, legacy)
            await s.commit()
            assert (
                decrypt(app.state.manager.settings, await s.get(McpServer, item["id"]))[
                    "transport"
                ]
                == "streamable-http"
            )
        # Editing the address updates the connection directly; no release/version step.
        changed = await one.put(
            f"/api/mcp/{item['id']}",
            json={"url": "https://changed.example.com/sse", "transport": "sse"},
        )
        assert changed.status_code == 200 and not changed.json()["has_credentials"]
        async with app.state.db.sessions() as s:
            assert (
                decrypt(app.state.manager.settings, await s.get(McpServer, item["id"]))[
                    "url"
                ]
                == "https://changed.example.com/sse"
            )
            assert (
                decrypt(app.state.manager.settings, await s.get(McpServer, item["id"]))[
                    "transport"
                ]
                == "sse"
            )
        changed = await one.put(
            f"/api/mcp/{item['id']}",
            json={"url": "https://changed.example.com/other-sse"},
        )
        assert changed.json()["transport"] == "sse"
        assert (
            await one.put(
                f"/api/mcp/{item['id']}/state",
                json={"id": item["id"], "enabled": False},
            )
        ).status_code == 200
        async with app.state.db.sessions() as s:
            assert not (await s.get(McpServer, item["id"])).enabled
        cleared = await one.put(
            f"/api/mcp/{item['id']}",
            json={"url": item["url"], "clear_credentials": True},
        )
        assert not cleared.json()["has_credentials"]
        assert (await one.delete(f"/api/mcp/{item['id']}")).status_code == 200


async def test_skill_gestures_authorize_and_freeze_public_and_private_versions(app):
    reviewer, _ = await admin(app)
    user = await authenticated(app, "two@example.com")
    manager = app.state.manager
    manager.settings.models = profiles()
    manager.client = Mock()
    async with aclosing(reviewer), aclosing(user):
        public = (
            await reviewer.post(
                "/api/skills/upload",
                files={"file": ("proof.zip", bundle(name="gesture-proof"))},
            )
        ).json()
        private = await create(user, "PRIVATE_GESTURE", "gesture-proof")
        assert (
            await user.put(f"/api/skill-installations/{public['id']}")
        ).status_code == 200
        choices = (await user.get("/api/capabilities")).json()["skills"]
        assert {
            (c["kind"], c["revision"]) for c in choices if c["name"] == "gesture-proof"
        } == {("published", public["revision"]), ("draft", private["revision"])}
        assert all(
            c["id"] != private["id"]
            for c in (await reviewer.get("/api/capabilities")).json()["skills"]
        )
        cid = (await user.post("/api/conversations", json={})).json()["id"]
        body = {
            "request_id": "explicit-private",
            "text": "/gesture-proof please follow the skill",
            "skills": [
                {"id": private["id"], "kind": "draft", "revision": private["revision"]}
            ],
        }
        result = await user.post(f"/api/conversations/{cid}/runs", json=body)
        assert result.status_code == 202, result.text
        tid = result.json()["id"]
        assert (await user.post(f"/api/conversations/{cid}/runs", json=body)).json()[
            "id"
        ] == tid
        changed = {
            **body,
            "skills": [
                {
                    "id": public["id"],
                    "kind": "published",
                    "revision": public["revision"],
                }
            ],
        }
        assert (
            await user.post(f"/api/conversations/{cid}/runs", json=changed)
        ).status_code == 409
        await user.put(
            f"/api/skill-authoring/drafts/{private['id']}/file",
            json={
                "version": private["version"],
                "path": "SKILL.md",
                "content": content("CHANGED_AFTER_ADMISSION", "gesture-proof"),
            },
        )
        async with app.state.db.sessions() as s:
            task = await s.get(Task, tid)
            binding = next(
                b for b in task.definition["skills"] if b["name"] == "gesture-proof"
            )
            assert binding["revision"] == private["revision"]
        # A plain typed slash gesture resolves the public catalog; normal paths do not.
        second = (await user.post("/api/conversations", json={})).json()["id"]
        admitted = await user.post(
            f"/api/conversations/{second}/runs",
            json={"text": "/gesture-proof do it", "request_id": "typed"},
        )
        assert admitted.status_code == 202
        async with app.state.db.sessions() as s:
            task = await s.get(Task, admitted.json()["id"])
            assert task.definition["skills"][0]["revision"] == public["revision"]
        other_cid = (await reviewer.post("/api/conversations", json={})).json()["id"]
        forged = {**body, "request_id": "forged"}
        assert (
            await reviewer.post(f"/api/conversations/{other_cid}/runs", json=forged)
        ).status_code == 404
        assert (
            await reviewer.get(f"/api/capabilities?conversation_id={cid}")
        ).status_code == 404


async def test_hidden_skill_cannot_be_explicitly_selected_and_bad_paths_are_rejected(
    app,
):
    user, _ = await admin(app)
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(user):
        text = (
            "---\nname: hidden-proof\ndescription: proof\n"
            "user-invocable: false\n---\nHIDDEN"
        )
        skill = (
            await user.post(
                "/api/skills/upload", files={"file": ("SKILL.md", text.encode())}
            )
        ).json()
        assert (
            await user.put(f"/api/skill-installations/{skill['id']}")
        ).status_code == 200
        assert not (await user.get("/api/capabilities")).json()["skills"]
        cid = (await user.post("/api/conversations", json={})).json()["id"]
        result = await user.post(
            f"/api/conversations/{cid}/runs",
            json={
                "text": "/hidden-proof run",
                "skills": [{"id": skill["id"], "revision": skill["revision"]}],
            },
        )
        assert result.status_code == 422
        for url in (
            "file:///etc/passwd",
            "https://user:password@example.com/mcp",
            "stdio://local",
            "bad-url",
        ):
            assert (await user.post("/api/mcp", json={"url": url})).status_code == 422
        assert (
            await user.post(
                "/api/mcp", json={"url": "https://example.com", "transport": "stdio"}
            )
        ).status_code == 422


async def test_example_title_uses_question_while_task_keeps_selected_skill(app):
    client, owner = await admin(app)
    app.state.manager.settings.models = profiles()
    app.state.manager.client = Mock()
    async with aclosing(client):
        async with app.state.db.sessions.begin() as session:
            chosen = seed_skill(session, owner, "stock-check")
            await session.flush()
            rev = await session.get(SkillRevision, chosen["revision"])
            rev.files = {"usage.json": "e30="}
            rev.definition = {**rev.definition, "metadata": {"title": "查库存"}}
            seed_skill(session, owner, "no-example")
        choices = (await client.get("/api/capabilities")).json()["skills"]
        assert [item["name"] for item in choices if item.get("has_example")] == [
            "stock-check"
        ]
        cid = (await client.post("/api/conversations")).json()["id"]
        for items in (
            choices,
            (await client.get("/api/skills")).json(),
            (await client.get("/api/skill-installations")).json(),
        ):
            entry = next(item for item in items if item["name"] == "stock-check")
            assert entry["title"] == "查库存"
        detail = (await client.get("/api/skills/" + chosen["id"])).json()
        assert detail["title"] == "查库存"
        prompt = "/stock-check 那一车够发吗？"
        accepted = await client.post(
            f"/api/conversations/{cid}/runs", json={"text": prompt, "skills": [chosen]}
        )
        assert accepted.status_code == 202, accepted.text
        async with app.state.db.sessions() as session:
            task = await session.get(Task, accepted.json()["id"])
            assert task.prompt == prompt
            chat = await session.get(Conversation, cid)
            assert chat.title == "那一车够发吗？"
