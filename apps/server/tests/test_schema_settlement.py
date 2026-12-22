"""The selected document must satisfy the whole contract before publication."""

import json
from contextlib import aclosing

import pytest
from conftest import authenticated
from sqlalchemy import select
from test_child_delivery import KEY, MCP, bind_receipt, settle
from test_delivery_files import upload
from test_task_coordination import series

from orchmesh.platform import artifacts
from orchmesh.platform.coordination import claim, delegate, task_result
from orchmesh.platform.lifecycle import Resume, advance, fail_boundary, finish
from orchmesh.platform.operations import identity, local_receipt, record_evidence
from orchmesh.platform.pauses import Action, pause
from orchmesh.platform.result_schema import ResultMismatch
from orchmesh.storage import Artifact, Delegation, Operation, Task

SCHEMA = {
    "type": "object",
    "properties": {
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"quantity": {"type": "integer", "minimum": 1}},
            },
        },
    },
}
PRIVATE = "private-ledger-value"
DOCUMENT = {"error": None, "lines": [{"quantity": 4}, {"quantity": PRIVATE}]}


@pytest.fixture
async def family(app):
    async with aclosing(await authenticated(app)) as client:
        return await series(app, client, 1, delivery="structured", result_schema=SCHEMA)


async def assert_rejected(service, root, child, error, *, pid=None):
    """Apply the same failure boundary as the workflow after transaction rollback."""
    assert "lines[1].quantity" in str(error) and PRIVATE not in str(error)
    async with service.db.sessions.begin() as session:
        task = await session.get(Task, child.task_id)
        assert task.outcome is None and task.resolution is None and task.pause_id == pid
        assert not await session.scalar(
            select(Artifact.id).where(Artifact.task_id == child.task_id)
        )
        await fail_boundary(
            session,
            service,
            child.task_id,
            str(error),
            token=None if pid else child,
            pid=pid,
        )

    # A valid first row cannot be read out of the rejected batch.
    page = await task_result(service, root, child.task_id, json_path=["lines", 0])
    assert page["status"] == "failed" and page["error"] == str(error)
    assert page["result"] is None and not page["artifacts"] and "original" not in page
    assert "没有可领取" in page["unavailable"]
    assert PRIVATE not in str(page)
    async with service.db.sessions() as session:
        link = (
            await session.scalars(
                select(Delegation).where(Delegation.target_id == child.task_id)
            )
        ).one()
        assert link.collected_at is None
        assert not await session.scalar(
            select(Artifact.id).where(Artifact.task_id == child.task_id)
        )


@pytest.mark.parametrize("source", ["input", "present", "mcp"])
async def test_invalid_business_row_rolls_back_every_source(family, tmp_path, source):
    service, root, child = family
    data = json.dumps(DOCUMENT).encode()
    async with service.db.sessions.begin() as session:
        task = await session.get(Task, child.task_id)
        if source == "input":
            row = upload(tmp_path, data)
            row.owner_id, row.conversation_id = root.owner, root.conversation_id
            session.add(row)
            grant = {"id": row.id, "name": row.name, "digest": row.digest}
            parent = await session.get(Task, root.task_id)
            parent.inputs.request_body = {
                **parent.inputs.request_body,
                "input_ids": [row.id],
            }
            for authorized in (parent, task):
                authorized.inputs.execution_spec = {
                    **authorized.inputs.execution_spec,
                    "grants": [grant],
                }
            key = row.id
        elif source == "present":
            item = await artifacts.store(
                tmp_path, child.task_id, KEY, 0, "ledger.json", data
            )
            raw = {"kind": "orchmesh.files.v1", "files": [item]}
            session.add(local_receipt(task, KEY, "present", {}, raw))
            key = item["id"]
        else:
            await bind_receipt(session, child, DOCUMENT, wrapped=True)
            key = KEY

    with pytest.raises(ResultMismatch) as failure:
        async with service.db.sessions.begin() as session:
            await settle(session, service, child, source, key)
    await assert_rejected(service, root, child, failure.value)
    if source == "input":
        async with service.db.sessions() as session:
            original = await session.get(Artifact, key)
            assert await artifacts.verified_bytes(tmp_path, original) == data


async def test_join_rechecks_the_document_and_rolls_back_the_wait(family):
    service, root, child = family
    async with service.db.sessions() as session:
        agent = (await session.get(Task, child.task_id)).agent_id
    sub = await delegate(service, child, "next", agent, "check", delivery="report")
    async with service.db.sessions.begin() as session:
        grandchild = await claim(session, sub["task_id"])
        await bind_receipt(session, child, DOCUMENT, wrapped=True)
        pid = await settle(session, service, child, "mcp", KEY)
        assert pid
    async with service.db.sessions.begin() as session:
        await finish(session, service, grandchild, "succeeded", {"summary": "ok"})

    with pytest.raises(ResultMismatch) as failure:
        async with service.db.sessions.begin() as session:
            await advance(session, service, child.task_id, pid)
    await assert_rejected(service, root, child, failure.value, pid=pid)


async def test_late_confirmed_mcp_value_cannot_bypass_the_frozen_schema(family):
    service, root, child = family
    async with service.db.sessions.begin() as session:
        await bind_receipt(session, child, None)
        await session.flush()
        operation = await session.get(Operation, (child.task_id, KEY))
        operation.receipt = None
        review = Action("pending", "review", {"operation_id": KEY, "tool": MCP})
        pid = await pause(session, child, [review])

    response = {"mcp_result": DOCUMENT}
    await record_evidence(service, child, KEY, MCP, {}, response, mcp_wrapped=True)
    async with service.db.sessions.begin() as session:
        resumed = await advance(session, service, child.task_id, pid)
        assert isinstance(resumed, Resume)
        assert resumed.results == {"pending": response}
        assert resumed.token.epoch > child.epoch

    with pytest.raises(ResultMismatch) as failure:
        async with service.db.sessions.begin() as session:
            await settle(session, service, resumed.token, "mcp", KEY)
    await assert_rejected(service, root, resumed.token, failure.value)
    async with service.db.sessions() as session:
        operation = await session.get(Operation, (child.task_id, KEY))
        assert operation.receipt == {
            "result": response,
            "mcp_wrapped": True,
            "result_digest": identity(response),
        }
