"""Tests for the guarded discovery variant only, using archived SQLite fixtures."""

import hashlib
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from orchmesh.platform.coordination import (
    NoLongerActive,
    assign,
    claim,
    delegate,
    task_result,
    task_statuses,
)
from orchmesh.platform.lifecycle import confirm_stop, finish, stop
from orchmesh.platform.operations import intent
from orchmesh.storage import AgentDefinition, AgentVersion, Artifact, Operation, Task
from test_task_coordination import configure, published, start


async def setup(app, client, monkeypatch):
    svc = configure(app)
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    root = await start(svc, owner, cid)
    agent = await published(svc, owner)
    a = await delegate(svc, root, "a", agent, "A")
    b = await delegate(svc, root, "b", agent, "B")
    version = a["version_id"]
    monkeypatch.setenv("LAB_SHARED_VERSIONS", version)
    async with svc.db.sessions.begin() as db:
        ar = await claim(db, a["task_id"])
        br = await claim(db, b["task_id"])
    return svc, root, agent, ar, br, version


async def card(svc, who, target):
    return next(r for r in await task_statuses(svc, who) if r["task_id"] == target)


async def settle(svc, tid, with_file=False):
    async with svc.db.sessions.begin() as db:
        actor = await claim(db, tid)
        await finish(db, svc, actor, "succeeded", {"summary": "OFFER_RESULT"})
        if with_file:
            path = svc.settings.data_dir / "result.txt"
            path.write_bytes(b"123")
            db.add(
                Artifact(
                    id="data",
                    owner_id=actor.owner,
                    conversation_id=actor.conversation_id,
                    task_id=tid,
                    name=path.name,
                    path=str(path),
                    size=3,
                    digest=hashlib.sha256(b"123").hexdigest(),
                )
            )


async def test_replay_pinning_and_confirmed_new(app, monkeypatch):
    async with aclosing(await authenticated(app)) as client:
        svc, root, agent, a, b, version = await setup(app, client, monkeypatch)
        n = svc.client.enqueue_in_transaction.call_count
        first = await delegate(svc, a, "first", agent, "east", share_as="east A")
        assert (
            await delegate(svc, a, "first", agent, "east", share_as="east A") == first
        )
        with pytest.raises(HTTPException, match="409"):
            await delegate(svc, a, "first", agent, "west", share_as="east A")
        saved = await delegate(
            svc, b, "same", agent, "east", version_id=version, share_as="east B"
        )
        assert saved == {**first, "reused": True}
        with pytest.raises(HTTPException, match="409"):
            await assign(svc, b, "same", task_id=first["task_id"])
        other = await delegate(svc, b, "diff", agent, "west", share_as="east A")
        assert other["review_existing"][0]["task_id"] == first["task_id"]
        assert svc.client.enqueue_in_transaction.call_count == n + 1
        west = await delegate(
            svc,
            b,
            "different",
            agent,
            "west",
            share_as="east A",
            reviewed_task_ids=[first["task_id"]],
        )
        assert west["task_id"] != first["task_id"] and not west["reused"]
        assert await delegate(svc, b, "diff", agent, "west", share_as="east A") == other
        private = await delegate(svc, a, "independent", agent, "east")
        assert private["task_id"] != first["task_id"]
        assert svc.client.enqueue_in_transaction.call_count == n + 3


async def test_private_cross_root_ancestor_no_permission_and_revoked(app, monkeypatch):
    async with aclosing(await authenticated(app)) as client:
        svc, root, agent, a, b, version = await setup(app, client, monkeypatch)
        private = await delegate(svc, a, "private", agent, "PRIVATE_BODY")
        tid = private["task_id"]
        assert "PRIVATE_BODY" not in str(await task_statuses(svc, b))
        assert "share_as" not in await card(svc, b, tid)
        for bad in (tid, "missing", root.task_id, b.task_id):
            with pytest.raises(HTTPException, match="404"):
                await assign(svc, b, "guess", task_id=bad)
        monkeypatch.delenv("LAB_SHARED_VERSIONS")
        with pytest.raises(HTTPException, match="403"):
            await delegate(svc, a, "leak", agent, "secret", share_as="exposed")
        monkeypatch.setenv("LAB_SHARED_VERSIONS", version)
        offered = await delegate(svc, a, "share", agent, "STOCK", share_as="inventory")
        cid = (await client.post("/api/conversations")).json()["id"]
        outsider = await start(svc, root.owner, cid, "other")
        with pytest.raises(HTTPException, match="404"):
            await assign(svc, outsider, "badroot", task_id=offered["task_id"])
        async with svc.db.sessions.begin() as db:
            offered_actor = await claim(db, offered["task_id"])
        below = await delegate(svc, offered_actor, "leaf", agent, "leaf")
        async with svc.db.sessions.begin() as db:
            child = await claim(db, below["task_id"])
        with pytest.raises(HTTPException, match="404"):
            await assign(svc, child, "parent", task_id=offered["task_id"])
        await assign(svc, b, "yes", task_id=offered["task_id"])
        monkeypatch.delenv("LAB_SHARED_VERSIONS")
        with pytest.raises(HTTPException, match="404"):
            await task_result(svc, b, offered["task_id"])
        await stop(svc, root.owner, root.conversation_id, b.task_id)
        with pytest.raises(NoLongerActive):
            await assign(svc, b, "yes", task_id=offered["task_id"])


async def test_material_requires_actual_collection_before_join(app, monkeypatch):
    async with aclosing(await authenticated(app)) as client:
        svc, root, agent, a, b, _ = await setup(app, client, monkeypatch)
        source = (
            await delegate(svc, a, "src", agent, "source", share_as="common data")
        )["task_id"]
        await settle(svc, source, True)
        await task_result(svc, a, source)
        downstream = (
            await delegate(
                svc,
                a,
                "down",
                agent,
                "private formula",
                input_ids=["data", "data"],
                share_as="analysis",
            )
        )["task_id"]
        await settle(svc, downstream)
        await assign(svc, b, "src", task_id=source)
        assert not (await card(svc, b, source))["collected"]
        assert "share_as" not in await card(svc, b, downstream)
        with pytest.raises(HTTPException, match="404"):
            await assign(svc, b, "try", task_id=downstream)
        assert (await task_result(svc, b, source))["artifacts"][0]["id"] == "data"
        assert (await card(svc, b, downstream))["can_reuse"]
        assert "OFFER_RESULT" not in str(await task_statuses(svc, b))
        with pytest.raises(HTTPException, match="404"):
            await task_result(svc, b, downstream)
        joined = await assign(svc, b, "use", task_id=downstream)
        assert await assign(svc, b, "use", task_id=downstream) == joined
        assert (await card(svc, b, downstream))["assigned"]
        assert (await task_result(svc, b, downstream))["result"] == "OFFER_RESULT"
        assert (await card(svc, b, downstream))["collected"]


async def test_new_version_is_distinct_and_stale_offer_is_rejected(app, monkeypatch):
    async with aclosing(await authenticated(app)) as client:
        svc, root, agent, a, b, original = await setup(app, client, monkeypatch)
        first = await delegate(svc, a, "v1", agent, "east", share_as="v1")
        assert (await card(svc, b, first["task_id"]))["can_reuse"]
        second = str(uuid.uuid4())
        async with svc.db.sessions.begin() as db:
            obj = await db.get(AgentDefinition, agent)
            obj.published_version = second
            db.add(
                AgentVersion(
                    id=second,
                    agent_id=agent,
                    definition={"name": "new", "tools": ["collaboration"]},
                )
            )
        monkeypatch.setenv("LAB_SHARED_VERSIONS", original + "," + second)
        with pytest.raises(HTTPException, match="404"):
            await assign(svc, b, "late", task_id=first["task_id"])
        assert await delegate(svc, a, "v1", agent, "east", share_as="v1") == first
        other = await delegate(svc, b, "v2", agent, "east", share_as="v1")
        assert other["version_id"] == second and other["task_id"] != first["task_id"]


@pytest.mark.parametrize("unknown", [False, True, None])
async def test_stop_retry_unknown_and_ownership(app, monkeypatch, unknown):
    async with aclosing(await authenticated(app)) as client:
        svc, root, agent, a, b, _ = await setup(app, client, monkeypatch)
        tid = (await delegate(svc, a, "create", agent, "stock", share_as="test"))[
            "task_id"
        ]
        await assign(svc, b, "borrow", task_id=tid)
        if unknown is not None:
            async with svc.db.sessions.begin() as db:
                actor = await claim(db, tid)
                task = await db.get(Task, actor.task_id)
                await intent(db, task, "op", "mcp__lab__send", {"id": 1})
                if unknown:
                    await db.flush()
                    op = await db.get(Operation, (tid, "op"))
                    op.receipt = {"acknowledged": True}
        await stop(svc, root.owner, root.conversation_id, tid)
        async with svc.db.sessions.begin() as db:
            await confirm_stop(db, svc, tid)
        assert (await task_result(svc, b, tid))["status"] == "cancelled"
        with pytest.raises(HTTPException, match="409"):
            await assign(svc, root, "join", task_id=tid)
        with pytest.raises(HTTPException, match="409"):
            await delegate(svc, b, "retry", agent, "stock", retry_of=tid)
        if unknown is None:
            redo = await delegate(svc, a, "retry", agent, "stock", retry_of=tid)
            assert redo["task_id"] != tid
        else:
            with pytest.raises(HTTPException, match="409"):
                await delegate(svc, a, "retry", agent, "stock", retry_of=tid)
            with pytest.raises(HTTPException, match="409"):
                await delegate(svc, b, "private", agent, "stock")
