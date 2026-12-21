"""Two FastAPI apps in one process compete for one DBOS runtime."""

import asyncio
import os
import secrets
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from harness import model_server
from migration import isolated_settings, migrate
from postgres import connect, database


async def run_task(app, password, key):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test/api/"
    ) as c:
        auth = await c.post(
            "login/access-token",
            data={"username": "acceptance@example.com", "password": password},
        )
        c.headers["Authorization"] = (
            "Bearer " + auth.raise_for_status().json()["access_token"]
        )
        cid = (await c.post("conversations", json={})).raise_for_status().json()["id"]
        r = await c.post(
            f"conversations/{cid}/runs", json={"text": key, "request_id": key}
        )
        r.raise_for_status()
        async with asyncio.timeout(15):
            while True:
                task = (
                    (await c.get(f"conversations/{cid}/tasks"))
                    .raise_for_status()
                    .json()[0]
                )
                if task["status"] == "succeeded":
                    assert task["result"] == key
                    break
                assert task["status"] in ("accepted", "running"), task["status"]
                await asyncio.sleep(0.15)


async def check(data, password):
    from orchmesh.config import Settings
    from orchmesh.main import app, create_app

    contender = create_app(Settings(data_dir=data / "other"))
    assert (
        app.state.manager.settings.data_dir != contender.state.manager.settings.data_dir
    )
    async with app.router.lifespan_context(app):
        await run_task(app, password, "BEFORE")
        try:
            async with contender.router.lifespan_context(contender):
                raise AssertionError("overlapping services")
        except RuntimeError as exc:
            assert "already owns" in str(exc)
        await run_task(app, password, "AFTER")
    again = create_app(Settings())
    async with again.router.lifespan_context(again):
        await run_task(again, password, "REBOUND")


def main():
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(lambda user, *_: {"content": user}) as model,
    ):
        dsn, db = connect(*pg)
        db.close()
        env = isolated_settings(dsn, folder)
        password = secrets.token_urlsafe(24)
        env.update(
            ORCHMESH_BOOTSTRAP_ADMIN_EMAIL="acceptance@example.com",
            ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD=password,
            ORCHMESH_MODEL_API_KEY="local-only",
            ORCHMESH_MODEL_BASE_URL=f"http://127.0.0.1:{model.server_port}/v1",
            ORCHMESH_MODEL_API="openai-completions",
            ORCHMESH_MODEL_ID="local-model",
            ORCHMESH_DEFAULT_MODEL="default",
            ORCHMESH_MODEL_REASONING_EFFORTS="{}",
            ORCHMESH_HTTP_PROXY="",
        )
        migrate(env, "upgrade", "head")
        with patch.dict(os.environ, env, clear=True):
            asyncio.run(check(Path(folder), password))
        assert vars(model)["actions"] == ["BEFORE", "AFTER", "REBOUND"]
        print("PASS contender excluded, worker healthy, clean restart")


if __name__ == "__main__":
    main()
