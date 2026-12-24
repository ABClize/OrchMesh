import uuid
from contextlib import aclosing

from conftest import authenticated

from orchmesh.config import Settings
from orchmesh.model_registry import catalog_path
from orchmesh.storage import User


async def admin(app):
    client = await authenticated(app)
    uid = uuid.UUID((await client.get("/api/me")).json()["id"])
    async with app.state.db.sessions.begin() as session:
        (await session.get(User, uid)).is_superuser = True
    return client, uid


async def test_admin_model_persistence_secrets_conflicts_and_capabilities(
    app, monkeypatch
):
    settings = app.state.manager.settings
    seen = []

    async def probe(settings, profile, *, test=False):
        seen.append((profile.api_key.get_secret_value(), test))
        return {"ok": True, "efforts": [{"id": "high", "name": "High"}]}

    monkeypatch.setattr("orchmesh.model_settings.probe_model", probe)
    client, uid = await admin(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        base = "/api/settings/models"
        assert (await other.get(base)).status_code == 403
        payload = dict(
            key="new",
            name="New Model",
            id="upstream",
            base_url="https://example.com/v1",
            provider="openai",
            api_key="secret-not-public",
            creating=True,
        )
        assert (await other.put(base, json=payload)).status_code == 403
        assert (await other.post(base + "/probe", json=payload)).status_code == 403
        result = await client.put(base, json=payload)
        assert result.status_code == 200, result.text
        assert "secret-not-public" not in result.text
        assert catalog_path(settings).stat().st_mode & 0o777 == 0o600
        loaded = Settings(_env_file=None, data_dir=settings.data_dir)
        assert loaded.resolve_model().api_key.get_secret_value() == "secret-not-public"
        public = (await other.get("/api/model")).json()
        assert public["models"][0]["efforts"] == [{"id": "high", "label": "high"}]
        catalog = (await client.get(base)).json()
        assert "secret-not-public" not in str(catalog)
        assert catalog["models"][0]["has_key"] is True
        assert (await client.put(base, json=payload)).status_code == 409
        edit = {
            **payload,
            "creating": False,
            "revision": catalog["revision"],
            "api_key": "",
            "name": "Edited",
        }
        assert (
            await client.post(base + "/probe?test=true", json=edit)
        ).status_code == 200
        assert seen[-1] == ("secret-not-public", True)
        assert (
            await client.put(
                base, json={**edit, "base_url": "https://other.example.com"}
            )
        ).status_code == 422
        assert (await client.put(base, json=edit)).status_code == 200
        assert loaded.resolve_model().name == "Edited"
        taskid = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            from scenarios import task_row

            task = task_row(uid, "c", tid=taskid, outcome=None)
            task.inputs.execution_spec["model"] = {"key": "new"}
            task.pause_id = "waiting"
            session.add(task)
        edit["revision"] = (await client.get(base)).json()["revision"]
        assert (await client.put(base, json=edit)).status_code == 409
        # Invalid payloads never echo their body, even if it includes a secret.
        invalid = await client.put(
            base, json={**edit, "api": "secret-invalid-protocol"}
        )
        assert invalid.status_code == 422
        assert "secret-invalid-protocol" not in invalid.text


async def test_probe_failure_never_persists_changes(app, monkeypatch):
    async def failed(*args, **kwargs):
        raise ValueError("Connection failed")

    monkeypatch.setattr("orchmesh.model_settings.probe_model", failed)
    client, _ = await admin(app)
    async with aclosing(client):
        payload = dict(
            key="new",
            name="New",
            id="upstream",
            base_url="https://example.com",
            api_key="private",
        )
        response = await client.put("/api/settings/models", json=payload)
        assert response.status_code == 422
        assert not catalog_path(app.state.manager.settings).exists()


async def test_invalid_profiles_cannot_poison_the_next_startup(app):
    from orchmesh.models import validate_model

    client, _ = await admin(app)
    settings = app.state.manager.settings
    async with aclosing(client):
        payload = dict(
            key="test",
            name="Test",
            id="upstream",
            base_url="https://example.com/v1",
            api_key="private-value",
        )
        for invalid in (
            {"reasoning_efforts": {"turbo": "high"}},
            {"reasoning_efforts": {"high": "turbo"}},
            {"base_url": "https://example.com/v1/chat/completions"},
            {"base_url": "https://example.com:99999"},
            {"base_url": "https://:private-value@example.com"},
            {"id": "   "},
            {"base_url": "https://api.anthropic.com"},
            {"base_url": "https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1"},
            {"base_url": "https://api.openai.com/v1", "api": "anthropic-messages"},
        ):
            for method, path in (
                ("PUT", "/api/settings/models"),
                ("POST", "/api/settings/models/probe"),
            ):
                response = await client.request(
                    method, path, json={**payload, **invalid}
                )
                assert response.status_code == 422, invalid
                assert "private-value" not in response.text
                assert not catalog_path(settings).exists()
        assert (await client.put("/api/settings/models", json=payload)).is_success
        validate_model(Settings(_env_file=None, data_dir=settings.data_dir))


async def test_admin_search_keeps_separate_credentials_and_disable_survives_restart(
    app,
):
    from orchmesh.platform.web_tools import search_route

    client, _ = await admin(app)
    other = await authenticated(app, "two@example.com")
    settings = app.state.manager.settings
    base = "/api/settings/search"
    payload = dict(
        api="dashscope",
        model="qwen4-max",
        api_key="search-secret",
        base_url="https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1",
        revision="environment",
        enabled=True,
    )
    async with aclosing(client), aclosing(other):
        assert (await other.put(base, json=payload)).status_code == 403
        assert (
            await client.put(
                base, json={**payload, "base_url": "https://other.org/api/v1"}
            )
        ).status_code == 422
        saved = await client.put(base, json=payload)
        assert saved.status_code == 200, saved.text
        assert "search-secret" not in saved.text and saved.json()["has_key"]
        assert (await client.put(base, json=payload)).status_code == 409
        assert not catalog_path(settings).exists()
        assert (
            settings.data_dir / "platform-search.json"
        ).stat().st_mode & 0o777 == 0o600
        loaded = Settings(
            _env_file=None,
            data_dir=settings.data_dir,
            search_model="old",
            search_base_url="https://old.invalid",
            search_api_key="old-key",
        )
        assert search_route(loaded) == {
            "api": "dashscope",
            "model": "qwen4-max",
            "endpoint": payload["base_url"],
        }
        admin_data = await client.get("/api/settings/models")
        assert admin_data.json()["search"] == saved.json()
        assert "search-secret" not in admin_data.text
        edit = {**payload, "revision": saved.json()["revision"], "api_key": ""}
        assert (
            await client.put(
                base,
                json={
                    **edit,
                    "base_url": payload["base_url"].replace("ws-test", "ws-other"),
                },
            )
        ).status_code == 422
        assert (
            await client.put(base, json={**edit, "api": "anthropic-messages"})
        ).status_code == 422
        kept = await client.put(base, json={**edit, "model": "new"})
        assert kept.is_success and search_route(loaded)["model"] == "new"
        disabled = await client.put(
            base, json={**edit, "revision": kept.json()["revision"], "enabled": False}
        )
        assert disabled.is_success and not disabled.json()["has_key"]
        assert search_route(loaded) is None


async def test_overview_reports_sources_and_vendor_levels_without_deployment_secrets(
    app,
):
    from pydantic import SecretStr

    client, _ = await admin(app)
    settings = app.state.manager.settings
    settings.model_id = "qwen4-max"
    settings.model_reasoning_efforts = None
    settings.model_base_url = (
        "https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    )
    settings.model_api_key = SecretStr("private-key")
    settings.database_dsn = SecretStr(
        "postgresql+psycopg://user:db-secret@hidden-host/test"
    )
    settings.search_api_key = SecretStr("search-secret")
    async with aclosing(client):
        first = await client.get("/api/settings/models")
        assert not any(
            value in first.text
            for value in (
                "db-secret",
                "hidden-host",
                "search-secret",
                "private-key",
            )
        )
        data = first.json()
        model = data["models"][0]
        assert model["supported_efforts"] == ["off", "low", "high", "xhigh"]
        assert "百炼" in str(data["runtime"])
        assert "ORCHMESH_DATABASE_URL" in str(data["runtime"])
        assert not data["search"]["enabled"] and "补齐" in data["search"]["status"]
        assert "ORCHMESH_MODEL_ID" in str(data["runtime"])
        assert any(p["key"] == "moonshot" for p in data["providers"])
        model.pop("has_key")
        assert model.pop("resolved_provider") == "alibaba"
        saved = await client.put("/api/settings/models", json=model)
        assert saved.is_success, saved.text
        updated = (await client.get("/api/settings/models")).json()
        assert "管理后台" in str(updated["runtime"])
        assert updated["search"] == data["search"]
        assert "private-key" not in str(updated)
        assert "runtime" not in (await client.get("/api/model")).json()


async def test_first_model_replaces_a_dangling_environment_default(app):
    from orchmesh.models import validate_model

    client, _ = await admin(app)
    settings = app.state.manager.settings
    settings.default_model = "default"
    async with aclosing(client):
        saved = await client.put(
            "/api/settings/models",
            json=dict(
                key="first",
                name="First",
                id="gpt-5.5-pro",
                api="openai-responses",
                base_url="https://api.openai.com/v1",
                api_key="offline",
            ),
        )
        assert saved.is_success
        loaded = Settings(_env_file=None, data_dir=settings.data_dir)
        validate_model(loaded)
        assert loaded.resolve_model().key == "first"
        assert loaded.resolve_model().effort_ids == ["medium", "high", "xhigh"]
    environment = Settings(
        _env_file=None,
        data_dir=settings.data_dir / "empty",
        model_id="gpt-5.5-pro",
        model_base_url="https://api.openai.com/v1",
        model_api="openai-responses",
        model_api_key="offline",
    )
    assert environment.resolve_model().effort_ids == ["medium", "high", "xhigh"]
