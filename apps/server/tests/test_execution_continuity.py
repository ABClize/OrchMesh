"""Tasks inherit only verified content and independently resolve capability grants."""

import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from scenarios import admit, configure, start
from sqlalchemy import select
from test_task_coordination import published

from orchmesh.platform.coordination import delegate
from orchmesh.platform.lifecycle import confirm_stop, finish
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import AgentDefinition, AgentVersion, SandboxBinding, Task


async def test_continuation_copies_history_pointer_and_checkpoint_without_a_vm(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, cid, first = await admit(service, client)
        token = await start(service, first)
        async with service.db.sessions.begin() as session:
            source = (await session.get(Task, first)).session_id
            await finish(
                session,
                service,
                token,
                "succeeded",
                {"source_session": source, "head": "entry-1", "checkpoint": "0" * 64},
            )
        next_task = await service.admit(owner, cid, "next", "2")
        assert next_task == await service.admit(owner, cid, "next", "2")
        async with service.db.sessions() as session:
            second = await session.get(Task, next_task)
            assert second.session_id != source
            assert second.inputs.start_after_entry == "entry-1"
            assert second.inputs.execution_spec["source_session"] == source
            assert second.inputs.execution_spec["checkpoint"] == "0" * 64
            assert await session.scalar(select(SandboxBinding)) is None
        next_token = await start(service, next_task)
        child = await delegate(
            service,
            next_token,
            "c",
            await published(service, owner),
            "work",
            delivery="report",
        )
        other = (await client.post("/api/conversations")).json()["id"]
        other_task = await service.admit(owner, other, "work", "3")
        async with service.db.sessions() as session:
            for tid in (child["task_id"], other_task):
                item = await session.get(Task, tid)
                assert item.session_id not in {second.session_id, source}
                assert not item.inputs.start_after_entry
                assert not item.inputs.execution_spec["checkpoint"]
                assert not item.inputs.execution_spec["source_session"]


@pytest.mark.parametrize("outcome", ["failed", "expired", "cancelled"])
async def test_interrupted_tasks_never_promote_their_unfinished_history(app, outcome):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(service, client)
        token = await start(service, tid)
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                token,
                "succeeded",
                {"head": "proof", "source_session": "valid", "checkpoint": "a" * 64},
            )
        interrupted = await service.admit(owner, cid, "interrupted", "second")
        if outcome == "cancelled":
            await client.post(
                f"/api/conversations/{cid}/stop", json={"task_id": interrupted}
            )
            async with service.db.sessions.begin() as session:
                await confirm_stop(session, service, interrupted)
        else:
            incomplete = await start(service, interrupted)
            async with service.db.sessions.begin() as session:
                await finish(
                    session, service, incomplete, outcome, {"error": "interrupted"}
                )
        fresh = await service.admit(owner, cid, "continue", "third")
        async with service.db.sessions() as session:
            inputs = (await session.get(Task, fresh)).inputs
            assert inputs.start_after_entry == "proof"
            assert inputs.execution_spec["source_session"] == "valid"
            assert inputs.execution_spec["checkpoint"] == "a" * 64


async def test_new_version_requires_consent_and_never_changes_an_admitted_task(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        async with service.db.sessions.begin() as session:
            session.add(
                AgentDefinition(
                    id="executor",
                    draft={"name": "Executor"},
                    owner_id=owner,
                    published_version="v1",
                )
            )
            for vid, tools in [("v1", ["execution"]), ("v2", [])]:
                session.add(
                    AgentVersion(
                        id=vid,
                        agent_id="executor",
                        definition={
                            "instructions": "Work",
                            "name": "Executor",
                            "tools": tools,
                        },
                    )
                )
        cid = (
            await client.post("/api/conversations", json={"agent_id": "executor"})
        ).json()["id"]
        first = await service.admit(owner, cid, "one", "1")
        token = await start(service, first)
        async with service.db.sessions.begin() as session:
            (await session.get(AgentDefinition, "executor")).published_version = "v2"
            await finish(session, service, token, "succeeded", {})
        assert await service.admit(owner, cid, "one", "1") == first
        with pytest.raises(HTTPException) as changed:
            await service.admit(owner, cid, "two", "2")
        assert changed.value.status_code == 409
        path = f"/api/conversations/{cid}/upgrade"
        stale = await client.post(path, json={"expected_published_version": "v1"})
        assert stale.status_code == 409
        accepted = await client.post(path, json={"expected_published_version": "v2"})
        assert accepted.raise_for_status().json()["agent_version"] == "v2"
        second = await service.admit(owner, cid, "two", "2")
        token = await start(service, second)
        async with service.db.sessions() as session:
            assert (await session.get(Task, first)).definition["tools"] == ["execution"]
            assert (await session.get(Task, second)).definition["tools"] == []
        with pytest.raises(PlatformToolError, match="EXECUTION_DENIED"):
            await service.sandboxes.reserve(token)
