"""Published MCP tools require a reviewed, caller-owned connection."""

import json
import uuid
from contextlib import aclosing
from unittest.mock import patch

import pytest
from conftest import authenticated
from fastapi import HTTPException
from scenarios import complete, configure
from test_platform import DEFINITION

from orchmesh.platform.coordination import claim
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.mcp_grants import connection_grant, connections
from orchmesh.platform.remote_tools import profiles
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import McpServer, Task


async def probe(client, server, *, param="string"):
    spec = {
        "name": f"mcp__{server['name']}__check",
        "description": "Check",
        "remote": "check",
        "connection": server["name"],
        "deferred": False,
        "schema": {"type": "object", "properties": {"value": {"type": param}}},
    }
    with patch("orchmesh.platform.remote_tools.list_tools", return_value=[spec]):
        response = await client.post(
            f"/api/mcp/{server['id']}/probe", json={"id": server["id"]}
        )
        assert response.json()["ok"]


async def connection(client, name, token="author-secret"):
    response = await client.post(
        "/api/mcp",
        json={"name": name, "url": "https://private.example/mcp", "token": token},
    )
    assert response.status_code == 200, response.text
    await probe(client, response.json())
    return response.json()


async def trial_conversation(client, agent):
    revision = (await client.get(f"/api/agents/{agent}")).json()["revision"]
    response = await client.post(
        "/api/conversations", json={"agent_id": agent, "trial_revision": revision}
    )
    response.raise_for_status()
    return response.json()["id"]


async def test_mcp_disabled_for_orchmesh_remains_available_to_bound_agents(app):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        mcp = await connection(client, "child-only")
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": False}
        )
        response = await client.post(
            "/api/agents", json={**DEFINITION, "mcps": [{"id": mcp["id"]}]}
        )
        assert response.status_code == 201, response.text
        agent = response.json()["id"]
        choices = (await client.get(f"/api/agents/{agent}/mcp")).json()
        assert choices[0]["orchmesh_enabled"] is False
        root_id = (await client.post("/api/conversations")).json()["id"]
        root_task = await manager.admit(owner, root_id, "Main assistant", "main-only")
        child_id = await trial_conversation(client, agent)
        child_task = await manager.admit(
            owner, child_id, "Child assistant", "child-only"
        )
        async with manager.db.sessions() as session:
            assert (
                await profiles(
                    session, manager.settings, await session.get(Task, root_task)
                )
                == []
            )
            configs = await profiles(
                session, manager.settings, await session.get(Task, child_task)
            )
            assert [c["serverName"] for c in configs] == ["child-only"]
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": True}
        )
        async with manager.db.sessions() as session:
            assert (
                len(
                    await profiles(
                        session, manager.settings, await session.get(Task, root_task)
                    )
                )
                == 0  # New personal grants only affect future tasks.
            )
            assert (
                len(
                    await profiles(
                        session, manager.settings, await session.get(Task, child_task)
                    )
                )
                == 1
            )


async def trial_proof(client, manager, owner, agent):
    cid = await trial_conversation(client, agent)
    tid = await manager.admit(owner, cid, "Labeled MCP trial", str(uuid.uuid4()))
    await complete(manager, tid)
    revision = (await client.get(f"/api/agents/{agent}")).json()["revision"]
    return {"trial_task_id": tid, "expected_revision": revision}


async def publish_trial(client, manager, owner, agent):
    proof = await trial_proof(client, manager, owner, agent)
    response = await client.post(f"/api/agents/{agent}/publish", json=proof)
    assert response.status_code == 200, response.text
    return response.json()


async def test_binding_requires_a_reviewable_catalog_and_accepts_only_an_id(app):
    async with aclosing(await authenticated(app)) as client:
        server = (
            await client.post(
                "/api/mcp",
                json={"url": "https://private.example/mcp", "name": "orders"},
            )
        ).json()
        binding = {"id": server["id"]}

        async def create(**extra):
            return await client.post(
                "/api/agents", json={**DEFINITION, "mcps": [{**binding, **extra}]}
            )

        assert (await create()).status_code == 422
        with patch("orchmesh.platform.remote_tools.list_tools", return_value=[]):
            await client.post(f"/api/mcp/{server['id']}/probe", json=binding)
        assert (await create()).status_code == 422
        await probe(client, server)
        assert (await create(revision="injected")).status_code == 422
        assert (await create()).status_code == 201


@pytest.mark.parametrize("change", ["target", "credentials", "schema"])
async def test_changed_grant_never_upgrades_trial_or_published_version(app, change):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        server = await connection(client, "orders")
        body = {**DEFINITION, "mcps": [{"id": server["id"]}]}
        agent = (await client.post("/api/agents", json=body)).json()["id"]
        publish = f"/api/agents/{agent}/publish"

        async def modify(step):
            if change == "schema":
                await probe(client, server, param=["integer", "boolean"][step])
            else:
                update = {"url": server["url"], "token": f"rotated-{step}"}
                if change == "target":
                    update = {"url": f"https://changed-{step}.example/mcp"}
                changed = await client.put(f"/api/mcp/{server['id']}", json=update)
                changed.raise_for_status()
                await probe(client, server)

        stale = await trial_proof(client, manager, owner, agent)
        await modify(0)
        assert (await client.post(publish, json=stale)).status_code == 409
        published = await publish_trial(client, manager, owner, agent)
        cid = (
            await client.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        tid = await manager.admit(owner, cid, "Use the frozen tools", "granted")
        await complete(manager, tid)
        await modify(1)
        with pytest.raises(HTTPException, match="MCP") as revoked:
            await manager.admit(owner, cid, "Use the same tools", "revoked")
        assert revoked.value.status_code == 409
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            assert task.version_id == published["published_version"]
            assert not await connections(session, task)
            # Even a fresh task grant cannot override its pinned version.
            current = connection_grant(await session.get(McpServer, server["id"]))
            task.inputs.execution_spec = {
                **task.inputs.execution_spec,
                "mcps": [{**current, "tool_loading": "eager"}],
            }
            assert not await connections(session, task)
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await profiles(session, manager.settings, task)


async def test_agent_mcp_configuration_is_owned_and_public_metadata_has_no_credentials(
    app,
):
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(author), aclosing(caller):
        owned = await connection(author, "research")
        foreign = await connection(caller, "private-caller", "caller-secret")
        body = {**DEFINITION, "mcps": [{"id": owned["id"]}]}
        response = await author.post("/api/agents", json=body)
        assert response.status_code == 201, response.text
        agent = response.json()
        assert agent["draft"]["mcps"] == body["mcps"]
        body["expected_revision"] = agent["revision"]
        choices = await author.get(f"/api/agents/{agent['id']}/mcp")
        assert choices.status_code == 200
        assert choices.json()[0]["id"] == owned["id"]
        assert (
            "author-secret" not in choices.text
            and "private.example" not in choices.text
        )
        assert (await caller.get(f"/api/agents/{agent['id']}/mcp")).status_code == 404
        assert (
            await author.put(
                f"/api/agents/{agent['id']}",
                json={**body, "mcps": [{"id": foreign["id"]}]},
            )
        ).status_code == 422
        assert (
            await author.put(
                f"/api/agents/{agent['id']}", json={**body, "mcps": body["mcps"] * 2}
            )
        ).status_code == 422
        await author.put(
            f"/api/mcp/{owned['id']}/state", json={"id": owned["id"], "enabled": False}
        )
        assert (
            await author.put(f"/api/agents/{agent['id']}", json=body)
        ).status_code == 200
        detail = (await author.get(f"/api/agents/{agent['id']}")).json()
        assert detail["draft_error"] is None


async def authorize_mcp(client, agent):
    path = f"/api/agents/{agent}/mcp-access"
    preview = (await client.get(path)).raise_for_status().json()
    assert preview["confirmation"] and not preview["granted"]
    payload = {k: preview[k] for k in ("version_id", "confirmation")}
    response = (await client.put(path, json=payload)).raise_for_status().json()
    assert response["granted"]
    return response["grant_id"], payload


async def test_published_agent_uses_only_authorized_personal_connection(app):
    manager = configure(app)
    author, caller = (
        await authenticated(app),
        await authenticated(app, "two@example.com"),
    )
    async with aclosing(author), aclosing(caller):
        author_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        owned = await connection(author, "research")
        replacement = await connection(author, "other-author")
        await connection(caller, "research", "caller-secret")
        body = {**DEFINITION, "mcps": [{"id": owned["id"]}]}
        agent = (await author.post("/api/agents", json=body)).json()["id"]
        path = f"/api/agents/{agent}"
        assert (await author.get(path)).json()["published_has_mcp"] is False
        published = await publish_trial(author, manager, author_id, agent)
        assert (await author.get(path)).json()["published_has_mcp"] is True
        visible = (await caller.get("/api/agents")).json()[0]
        assert "draft" not in visible and owned["id"] not in json.dumps(visible)
        assert "published_has_mcp" not in visible
        assert "author-secret" not in json.dumps(visible)
        assert "private.example" not in json.dumps(visible)
        cid = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        assert visible["requires_mcp"] and visible["mcp_count"] == 1
        own = (await author.get("/api/agents")).json()[0]
        assert not own["requires_mcp"] and own["mcp_count"] == 1
        with pytest.raises(HTTPException) as missing:
            await manager.admit(caller_id, cid, "No consent", "denied")
        assert missing.value.status_code == 403
        path = f"/api/agents/{agent}/mcp-access"
        preview = (await caller.get(path)).raise_for_status()
        for secret in (
            owned["id"],
            "author-secret",
            "caller-secret",
            "private.example",
        ):
            assert secret not in preview.text
        assert preview.json()["connections"] == [
            {"name": "research", "tools": ["check"]}
        ]
        await authorize_mcp(caller, agent)
        tid = await manager.admit(caller_id, cid, "Use my MCP", "shared-mcp")
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            assert task.version_id == published["published_version"]
            assert "secret" not in json.dumps(task.definition)
            [config] = await profiles(session, manager.settings, task)
            assert set(config) == {"serverName", "snapshot"}
            [spec] = config["snapshot"]
            [server] = await profiles(
                session, manager.settings, task, "research", spec=spec
            )
            assert server["headers"]["Authorization"] == "Bearer caller-secret"
            [binding] = task.version.definition["mcps"]
            assert set(binding) == {"id", "name", "revision", "catalog_revision"}
            assert binding == connection_grant(
                await session.get(McpServer, owned["id"])
            )
            original = task.inputs.execution_spec
            task.inputs.execution_spec = {
                **original,
                "mcps": [{"id": replacement["id"], "name": "other-author"}],
            }
            with pytest.raises(PlatformToolError, match="版本不一致"):
                await profiles(session, manager.settings, task)
            task.inputs.execution_spec = original
        edited = await author.put(
            f"/api/agents/{agent}",
            json={
                **body,
                "mcps": [{"id": replacement["id"]}],
                "expected_revision": published["revision"],
            },
        )
        edited.raise_for_status()
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            configs = await profiles(session, manager.settings, task)
            assert configs[0]["serverName"] == "research"
        await author.put(
            f"/api/mcp/{owned['id']}",
            json={
                "url": "https://changed.example/mcp",
                "token": "rotated-secret",
                "name": "renamed",
            },
        )
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await profiles(session, manager.settings, task)
        await author.delete(f"/api/mcp/{owned['id']}")
        async with manager.db.sessions() as session:
            with pytest.raises(PlatformToolError, match="MCP"):
                await profiles(session, manager.settings, await session.get(Task, tid))
        another = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        with pytest.raises(HTTPException, match="MCP"):
            await manager.admit(
                caller_id, another, "Unavailable shared MCP", "revoked-mcp"
            )


async def test_only_author_keeps_admitted_access_after_delisting(app):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as caller,
    ):
        author_id = uuid.UUID((await author.get("/api/me")).json()["id"])
        caller_id = uuid.UUID((await caller.get("/api/me")).json()["id"])
        server = await connection(author, "orders")
        body = {**DEFINITION, "mcps": [{"id": server["id"]}]}
        agent = (await author.post("/api/agents", json=body)).json()["id"]
        published = await publish_trial(author, manager, author_id, agent)
        await connection(caller, "orders", "personal")
        await authorize_mcp(caller, agent)
        author_cid = (
            await author.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        tid = await manager.admit(author_id, author_cid, "Read order", "author")
        cid = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        other = await manager.admit(caller_id, cid, "Read order", "already-admitted")

        path = f"/api/agents/{agent}"
        offline = await author.post(
            path + "/unpublish", json={"expected_revision": published["revision"]}
        )
        revision = offline.raise_for_status().json()["revision"]
        async with manager.db.sessions() as session:
            assert not await connections(session, await session.get(Task, other))
            task = await session.get(Task, tid)
            [config] = await profiles(session, manager.settings, task)
            [spec] = config["snapshot"]
            assert await profiles(session, manager.settings, task, "orders", spec=spec)
            assert server["id"] in await connections(session, task)

        archived = await author.delete(path, params={"expected_revision": revision})
        archived.raise_for_status()
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            assert not await connections(session, task)
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await profiles(session, manager.settings, task, "orders", spec=spec)


async def test_agent_mcp_selection_does_not_change_default_assistant_autoload(app):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        mcp = await connection(client, "personal")
        await client.put(
            f"/api/mcp/{mcp['id']}/state", json={"id": mcp["id"], "enabled": True}
        )
        plain = (await client.post("/api/conversations")).json()["id"]
        plain_task = await manager.admit(
            owner, plain, "Default assistant", "default-mcp"
        )
        agent = (await client.post("/api/agents", json=DEFINITION)).json()["id"]
        cid = await trial_conversation(client, agent)
        trial = await manager.admit(owner, cid, "No bound MCP", "empty-mcp")
        async with manager.db.sessions() as session:
            assert (
                len(
                    await profiles(
                        session, manager.settings, await session.get(Task, plain_task)
                    )
                )
                == 1
            )
            assert (
                await profiles(
                    session, manager.settings, await session.get(Task, trial)
                )
                == []
            )


async def test_mcp_consent_cannot_be_replayed_after_drift_or_revocation(app):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as caller,
    ):
        uid = uuid.UUID((await author.get("/api/me")).json()["id"])
        personal = await connection(caller, "orders", "caller-secret")
        server = await connection(author, "orders")
        body = {**DEFINITION, "mcps": [{"id": server["id"]}]}
        agent = (await author.post("/api/agents", json=body)).json()["id"]
        await publish_trial(author, manager, uid, agent)
        path = f"/api/agents/{agent}/mcp-access"

        async def preview():
            return (await caller.get(path)).raise_for_status().json()

        old = await preview()
        payload = {k: old[k] for k in ("version_id", "confirmation")}
        assert (
            await caller.put(path, json={**payload, "version_id": "changed"})
        ).status_code == 409
        for url, param in [
            ("https://wrong.example/mcp", "string"),
            (personal["url"], "integer"),
        ]:
            (
                await caller.put(f"/api/mcp/{personal['id']}", json={"url": url})
            ).raise_for_status()
            await probe(caller, personal, param=param)
            assert not (await preview())["confirmation"]
            assert (await caller.put(path, json=payload)).status_code == 409
        await probe(caller, personal)
        assert (await caller.put(path, json=payload)).status_code == 409
        grant_id, request = await authorize_mcp(caller, agent)
        cid = (
            await caller.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        owner = uuid.UUID((await caller.get("/api/me")).json()["id"])
        tid = await manager.admit(owner, cid, "A", "granted")
        params = {"grant_id": grant_id}
        assert (await author.delete(path, params=params)).status_code == 409
        (await caller.delete(path, params=params)).raise_for_status()
        assert (await caller.put(path, json=request)).status_code == 409
        new_id, _ = await authorize_mcp(caller, agent)
        assert new_id != grant_id
        assert (await caller.delete(path, params=params)).status_code == 409
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            assert not await connections(session, task)
        async with manager.db.sessions.begin() as session:
            token = await claim(session, tid)
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await finish(
                    session, manager, token, "succeeded", {"summary": "late answer"}
                )


async def test_optional_connection_only_blocks_context_if_a_receipt_was_used(app):
    from pydantic_ai import RunContext
    from pydantic_ai.messages import ModelRequest, ToolReturnPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.test import TestModel as Stub
    from pydantic_ai.usage import RunUsage
    from toolkit import all_tools

    from orchmesh.platform.context_model import ContextModel
    from orchmesh.platform.dependencies import RunDeps
    from orchmesh.platform.operations import local_receipt
    from orchmesh.platform.outputs import project_outputs, read_tool_result

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]

        async def enable(row, enabled):
            key = row["id"]
            (
                await client.put(
                    f"/api/mcp/{key}/state", json={"id": key, "enabled": enabled}
                )
            ).raise_for_status()

        orders = await connection(client, "orders")
        unused = await connection(client, "unused")
        await enable(orders, True)
        await enable(unused, True)
        tid = await service.admit(owner, cid, "check", "optional")
        tool = "mcp__orders__check"
        text = "private-value " * 400
        async with service.db.sessions.begin() as session:
            token = await claim(session, tid)
            task = await session.get(Task, tid)
            session.add(local_receipt(task, "op", tool, {}, text))
            # A late response that never returned content does not taint the task.
            session.add(
                local_receipt(
                    task,
                    "late",
                    "mcp__unused__check",
                    {},
                    {"error": "MCP_RESULT_REVOKED"},
                )
            )

        deps = RunDeps(service, all_tools(token))
        model = ContextModel(Stub(), deps)
        messages = [ModelRequest([ToolReturnPart(tool, text, "op")])]
        ctx = RunContext(deps=deps, model=Stub(), usage=RunUsage(), messages=messages)
        ref = project_outputs(messages)[0].parts[0].content["ref"]
        await enable(unused, False)
        assert (await read_tool_result(ctx, ref))["text"].startswith("private-value")
        assert (
            await model._messages(messages, None, ModelRequestParameters()) == messages
        )
        await enable(orders, False)
        with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
            await model.request(messages, None, ModelRequestParameters())
        with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
            await read_tool_result(ctx, ref)
        async with service.db.sessions.begin() as session:
            with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
                await finish(session, service, token, "succeeded", {"summary": text})
