import uuid
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from conftest import authenticated
from scenarios import task_row

from orchmesh.auth import Auth
from orchmesh.storage import User


async def test_streams_release_login_transaction_before_waiting(app, monkeypatch):
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with app.state.db.sessions.begin() as session:
            session.add(task_row(owner, cid, tid="live", outcome=None))

        auth = app.state.auth
        resolve = AsyncMock(wraps=auth.resolve)
        monkeypatch.setattr(auth, "resolve", resolve)
        transactions = []

        async def expire_on_next_check(token):
            session = resolve.await_args.args[1]
            transactions.append(session.in_transaction())
            return None

        monkeypatch.setattr(auth, "stream_identity", expire_on_next_check)
        for path in (
            f"conversations/{cid}",
            f"conversations/{cid}/graph",
            "tasks/live",
        ):
            response = await client.get(f"/api/{path}/events")
            assert response.status_code == 200
            assert "event: unauthorized" in response.text
        assert transactions == [False, False, False]


def advance_token_clock(monkeypatch: pytest.MonkeyPatch, instant: datetime) -> None:
    class TokenClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    # Advance validation time without waiting or changing the OS/application clock.
    monkeypatch.setattr("jwt.api_jwt.datetime", TokenClock)


async def test_default_login_survives_overnight_but_still_expires(app, monkeypatch):
    issued_at = datetime.now(UTC)
    client = await authenticated(app)
    async with aclosing(client):
        token = client.headers["Authorization"][7:]
        for elapsed in (timedelta(hours=2), timedelta(days=1), timedelta(days=6)):
            advance_token_clock(monkeypatch, issued_at + elapsed)
            response = await client.get("/api/me")
            assert response.status_code == 200, f"Login lost after {elapsed}"
            assert await app.state.auth.valid_token(token)

        advance_token_clock(monkeypatch, issued_at + timedelta(days=7, minutes=1))
        assert (await client.get("/api/me")).status_code == 401
        assert not await app.state.auth.valid_token(token)


async def test_custom_login_lifetime_remains_authoritative(app, monkeypatch):
    monkeypatch.setattr(app.state.manager.settings, "access_token_expire_minutes", 1)
    issued_at = datetime.now(UTC)
    client = await authenticated(app)
    async with aclosing(client):
        assert (await client.get("/api/me")).status_code == 200
        advance_token_clock(monkeypatch, issued_at + timedelta(minutes=2))
        assert (await client.get("/api/me")).status_code == 401


async def test_recreating_auth_preserves_login_and_disabled_accounts_are_rejected(app):
    client = await authenticated(app)
    async with aclosing(client):
        token = client.headers["Authorization"][7:]
        recreated = Auth(app.state.db, app.state.manager.settings)
        assert await recreated.valid_token(token)
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with app.state.db.sessions.begin() as session:
            user = await session.get(User, owner)
            assert user is not None
            user.is_active = False
        assert (await client.get("/api/me")).status_code == 401
        assert not await recreated.valid_token(token)
