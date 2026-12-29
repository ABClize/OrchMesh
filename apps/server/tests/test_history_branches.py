"""HTTP-level tests of authorized task forks. Real Harness fork tests use PostgreSQL."""

import json
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from scenarios import complete, configure, start
from test_agent_mcp import connection
from test_task_coordination import published

from orchmesh.platform.coordination import delegate
from orchmesh.platform.sharing import delegable_files
from orchmesh.platform.turn import prepare
from orchmesh.storage import Conversation, Task


async def upload(client, cid, name="plan.txt"):
    response = await client.post(
        f"/api/conversations/{cid}/inputs", files={"file": (name, b"plan")}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_fork_freezes_selected_prefix_files_without_mutating_source(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        source = f"/api/conversations/{cid}"
        grant = await upload(client, cid)
        first = await service.admit(owner, cid, "v1", "one", delegable_file_ids=[grant])
        assert (await client.post(source + "/fork")).status_code == 409
        await complete(service, first)
        second_grant = await upload(client, cid)
        second = await service.admit(owner, cid, "v2", "two")
        await complete(service, second)
        assert (
            await client.post(source + "/fork", json={"source_task_id": "unknown"})
        ).status_code == 404
        unsent = await upload(client, cid)
        previous = (await client.get(source)).json()
        first_message, second_message = previous["messages"]
        assert [f["id"] for f in first_message["uploads"]] == [grant]
        assert [f["id"] for f in second_message["uploads"]] == [second_grant]
        original = first_message["uploads"][0]
        assert original["source"] == "upload"
        assert original["path"] == f"@artifacts/{grant}/plan.txt"
        assert unsent not in str(previous)
        fork = (
            await client.post(source + "/fork", json={"source_task_id": first})
        ).json()["id"]
        dest = f"/api/conversations/{fork}"
        snapshot = (await client.get(dest)).json()
        assert len(snapshot["messages"]) == 1 and snapshot["history_notice"]
        assert snapshot["messages"][0]["task_id"] is None
        assert snapshot["messages"][0]["uploads"] == [original]
        assert second_grant not in str(snapshot)
        assert (await client.get(source)).json() == previous
        nested = (await client.post(dest + "/fork")).json()["id"]
        for branch in (fork, nested):
            choices = await client.get(
                f"/api/conversations/{branch}/inputs?delegable=true"
            )
            assert [row["id"] for row in choices.json()] == [grant]
            assert (await client.get(f"/api/conversations/{branch}")).json()[
                "history_notice"
            ]
            next_task = await service.admit(owner, branch, "continue", "key-" + branch)
            async with service.db.sessions() as session:
                row = await session.get(Task, next_task)
                assert [g["id"] for g in row.inputs.execution_spec["grants"]] == [grant]
                assert not await delegable_files(session, row, {grant})
                assert not row.inputs.start_after_entry
                assert second_grant not in str(row.inputs.execution_spec)
                assert row.prompt == "continue"


async def test_child_files_must_be_explicit_and_from_authorized_parent_scope(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid, other = [
            (await client.post("/api/conversations")).json()["id"] for _ in range(2)
        ]
        grant = await upload(client, cid)
        private = await upload(client, cid, "bottom-price.csv")
        outside = await upload(client, other)
        personal = await connection(client, "parent-only")
        (
            await client.put(
                f"/api/mcp/{personal['id']}/state",
                json={"id": personal["id"], "enabled": True},
            )
        ).raise_for_status()
        tid = await service.admit(owner, cid, "main", "one", delegable_file_ids=[grant])
        root = await start(service, tid)
        async with service.db.sessions.begin() as session:
            parent = await session.get(Task, tid)
            turn = await prepare(session, parent, root)
            files = json.loads(turn.material)["files"]
            assert {f["id"]: f["can_delegate"] for f in files} == {
                grant: True,
                private: False,
            }
            assert set(await delegable_files(session, parent, {grant, private})) == {
                grant
            }
        agent = await published(service, owner)
        denied = await client.post(
            f"/api/conversations/{cid}/inputs", files={"file": ("late", b"late")}
        )
        assert denied.status_code == 409
        with pytest.raises(HTTPException) as exc:
            await delegate(
                service,
                root,
                "bad",
                agent,
                "work",
                delivery="report",
                input_ids=[grant, private],
            )
        assert exc.value.status_code == 404
        with pytest.raises(HTTPException):
            await delegate(
                service,
                root,
                "outside",
                agent,
                "work",
                delivery="report",
                input_ids=[outside],
            )
        for key, ids in [("public", [grant]), ("independent", [])]:
            task = await delegate(
                service, root, key, agent, "work", delivery="report", input_ids=ids
            )
            async with service.db.sessions() as session:
                child = await session.get(Task, task["task_id"])
                assert [g["id"] for g in child.inputs.execution_spec["grants"]] == ids
                parent = await session.get(Task, tid)
                assert parent.inputs.execution_spec["mcps"][0]["id"] == personal["id"]
                assert child.session_id != parent.session_id
                assert not child.inputs.execution_spec["checkpoint"]
                assert not child.inputs.execution_spec["source_session"]
                assert not child.inputs.start_after_entry
                assert not child.inputs.execution_spec["mcps"]
            if ids:
                worker = await start(service, child.id)
                async with service.db.sessions() as session:
                    turn = await prepare(
                        session, await session.get(Task, child.id), worker
                    )
                    files = json.loads(turn.material)["files"]
                    assert [(f["id"], f["can_delegate"]) for f in files] == [
                        (grant, False)
                    ]
                another = await published(service, owner, name="helper")
                with pytest.raises(HTTPException) as denied_forward:
                    await delegate(
                        service,
                        worker,
                        "forward",
                        another,
                        "forward",
                        delivery="report",
                        input_ids=ids,
                    )
                assert denied_forward.value.status_code == 404
                await delegate(
                    service, worker, "safe", another, "no files", delivery="report"
                )


async def test_file_consent_is_per_request_and_does_not_change_read_access(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        cid, other = [
            (await client.post("/api/conversations")).json()["id"] for _ in range(2)
        ]
        first, second = await upload(client, cid), await upload(client, cid)
        foreign = await upload(client, other)
        base = f"/api/conversations/{cid}"
        path = base + "/runs"
        body = {"request_id": "one", "text": "read this"}

        async def post(ids):
            return await client.post(path, json={**body, "delegable_file_ids": ids})

        assert (await post([first, foreign])).status_code == 404
        assert (await post([first] * 101)).status_code == 422
        assert service.client.enqueue_in_transaction.call_count == 0
        result = (await post([second, first])).raise_for_status().json()
        assert (await post([first, second, first])).json() == result
        assert (await post([first])).status_code == 409
        assert service.client.enqueue_in_transaction.call_count == 1
        await complete(service, result["id"])
        next_task = (await client.post(path, json={"text": "continue"})).json()["id"]
        async with service.db.sessions() as session:
            row = await session.get(Task, next_task)
            assert {f["id"] for f in row.inputs.execution_spec["grants"]} == {
                first,
                second,
            }
            assert not await delegable_files(session, row, {first, second})


async def test_request_identity_is_owner_scoped_across_conversations(app):
    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as one,
        aclosing(await authenticated(app, "two@example.com")) as two,
    ):
        cid, second, other = [
            (await c.post("/api/conversations")).json()["id"] for c in (one, one, two)
        ]
        data = {"text": "work", "request_id": "shared"}

        def runs(id):
            return f"/api/conversations/{id}/runs"

        root = (await one.post(runs(cid), json=data)).json()["id"]
        assert (await one.post(runs(second), json=data)).status_code == 409
        assert (await two.post(runs(cid), json=data)).status_code == 404
        their = (await two.post(runs(other), json=data)).json()["id"]
        async with service.db.sessions() as session:
            first = await session.get(Task, root)
            other = await session.get(Task, their)
            assert (
                first.owner_id != other.owner_id
                and first.session_id != other.session_id
            )
            assert first.inputs.request_body == other.inputs.request_body
        assert service.client.enqueue_in_transaction.call_count == 2


async def test_read_only_import_fork_keeps_display_and_starts_a_clean_model_history(
    app,
):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        file = await upload(client, cid)
        async with service.db.sessions.begin() as session:
            source = await session.get(Conversation, cid)
            source.legacy = True
            source.legacy_messages = [
                {"role": "assistant", "content": "old", "task_id": "spoof"}
            ]
        url = f"/api/conversations/{cid}"
        assert (
            await client.post(url + "/runs", json={"text": "go"})
        ).status_code == 409
        fresh = (await client.post(url + "/fork")).json()["id"]
        snapshot = (await client.get(f"/api/conversations/{fresh}")).json()
        assert snapshot["history_notice"] and not snapshot["read_only"]
        (old,) = snapshot["messages"]
        assert old["task_id"] is None and old["role"] == "assistant"
        assert old["content"] == [{"type": "text", "text": "old"}]
        new = await service.admit(owner, fresh, "now", "key")
        async with service.db.sessions() as session:
            inputs = (await session.get(Task, new)).inputs
            assert inputs.start_after_entry is None
            assert inputs.execution_spec["grants"][0]["id"] == file
            assert "old" not in str(inputs.request_body)
