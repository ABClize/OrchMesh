from contextlib import aclosing
from unittest.mock import Mock

from conftest import authenticated
from test_model_settings import admin
from test_models import profiles
from test_skill_authoring import content, create
from test_skills import bundle

from orchmesh.platform.mcp import decrypt, encrypt
from orchmesh.storage import McpServer, Task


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
