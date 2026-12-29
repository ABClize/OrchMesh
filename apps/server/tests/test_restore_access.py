"""An offline restore is a new authorization boundary, unlike a restart."""

import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from cryptography.fernet import InvalidToken
from scenarios import configure
from test_agent_mcp import authorize_mcp, connection, probe, publish_trial
from test_platform import DEFINITION

from orchmesh.platform.mcp import reset_restored_connections
from orchmesh.platform.mcp_config import decrypt
from orchmesh.platform.mcp_grants import connection_grant
from orchmesh.storage import AgentMcpAccess, McpServer


@pytest.mark.parametrize("revoked", [False, True])
async def test_unsubmitted_preview_and_old_binding_cannot_survive_restore(app, revoked):
    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as caller,
    ):
        owner = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        server = await connection(author, "orders")
        personal = await connection(caller, "orders", "personal")
        draft = await author.post(
            "/api/agents", json={**DEFINITION, "mcps": [{"id": server["id"]}]}
        )
        agent = draft.raise_for_status().json()["id"]
        await publish_trial(author, service, owner, agent)
        path = f"/api/agents/{agent}/mcp-access"
        if revoked:
            prior, _ = await authorize_mcp(caller, agent)
            (await caller.delete(path, params={"grant_id": prior})).raise_for_status()
        old = (await caller.get(path)).raise_for_status().json()
        assert old["confirmation"] and not old["grant_id"]
        proof = {key: old[key] for key in ("version_id", "confirmation")}
        async with service.db.sessions.begin() as session:
            access = await session.get(
                AgentMcpAccess, (caller_id, agent, old["version_id"])
            )
            if revoked:
                assert access and not access.bindings
                old_id = access.grant_id
            else:
                assert access is None
            row = await session.get(McpServer, personal["id"])
            previous = connection_grant(row)
            original = decrypt(service.settings, row)
            await reset_restored_connections(session, service.settings)
        await probe(author, server)
        await probe(caller, personal)
        async with service.db.sessions() as session:
            if revoked:
                access = await session.get(
                    AgentMcpAccess, (caller_id, agent, old["version_id"])
                )
                assert access and access.grant_id != old_id and not access.bindings
            row = await session.get(McpServer, personal["id"])
            assert decrypt(service.settings, row) == original
            assert connection_grant(row) != previous
        assert (await caller.put(path, json=proof)).status_code == 409
        await publish_trial(author, service, owner, agent)
        assert (await caller.put(path, json=proof)).status_code == 409
        _, new = await authorize_mcp(caller, agent)
        assert new["version_id"] != proof["version_id"]


async def test_unreadable_backup_never_partly_rotates_authorizations(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as author:
        owner = uuid.UUID((await author.get("/api/me")).json()["id"])
        server = await connection(author, "orders")
        async with service.db.sessions.begin() as session:
            row = await session.get(McpServer, server["id"])
            row.enabled = True
            config = row.encrypted_config
            session.add(
                AgentMcpAccess(
                    owner_id=owner,
                    agent_id="test",
                    version_id="candidate",
                    grant_id="prior",
                    bindings=[connection_grant(row)],
                )
            )
            session.add(
                McpServer(
                    id="zz",
                    name="broken",
                    owner_id=owner,
                    encrypted_config="unreadable",
                )
            )
        with pytest.raises(InvalidToken):
            async with service.db.sessions.begin() as session:
                await reset_restored_connections(session, service.settings)
        async with service.db.sessions() as session:
            row = await session.get(McpServer, server["id"])
            assert row.enabled and row.last_probe
            assert row.encrypted_config == config
            access = await session.get(AgentMcpAccess, (owner, "test", "candidate"))
            assert access.grant_id == "prior" and access.bindings == [
                connection_grant(row)
            ]
