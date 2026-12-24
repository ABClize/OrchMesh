"""A model can choose a source, never manufacture a verified original."""

import json
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import authenticated
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.usage import RunUsage
from sqlalchemy import select
from test_delivery_files import upload
from test_task_coordination import series
from toolkit import all_tools, invoke

from orchmesh.platform import artifacts
from orchmesh.platform.coordination import task_result
from orchmesh.platform.delivery import Selection, deliver_result
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.mcp_grants import connection_grant
from orchmesh.platform.operations import UNKNOWN_RECEIPT, identity, local_receipt
from orchmesh.platform.outputs import project_outputs
from orchmesh.platform.result_pages import result_page
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Artifact, Delegation, McpServer, Task

MCP = "mcp__ledger__check"
KEY = "e" * 64


@pytest.fixture
async def family(app):
    async with aclosing(await authenticated(app)) as client:
        return await series(app, client, delivery="original")


@pytest.fixture
async def structured_family(app, wrapped):
    rows = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "amount": {"type": "integer", "minimum": 0},
                "flag": {"type": "boolean"},
                "code": {"type": "string", "minLength": 1},
            },
        },
    }
    schema = {"type": "object", "properties": {"items": rows}}
    if not wrapped:
        schema = {"type": "object", "properties": {"mcp_result": schema}}
    async with aclosing(await authenticated(app)) as client:
        return await series(app, client, delivery="structured", result_schema=schema)


async def test_reference_must_have_provenance_in_this_child_run(family):
    service, root, child, _ = family
    actual = ToolReturnPart(
        MCP, {"amount": 99}, "same", metadata={"delivery_operation": KEY}
    )
    raw: list[ModelMessage] = [ModelRequest([actual])]
    projected = project_outputs(raw)[0].parts[0]
    assert isinstance(projected, ToolReturnPart)
    assert isinstance(projected.content, dict)
    preview = dict(projected.content)
    ref = preview["ref"]
    assert isinstance(ref, str) and ref == KEY[:24] and KEY not in str(preview)
    assert preview["deliver"] == "deliver_result" and "read" not in preview
    assert raw[0].parts[0] is actual and actual.content == {"amount": 99}
    turn = replace(all_tools(child), delivery="original")
    ctx = RunContext(
        model=StubModel(), usage=RunUsage(), messages=raw, deps=RunDeps(service, turn)
    )
    assert deliver_result(ctx, ref) == Selection("mcp", KEY)
    with pytest.raises(ModelRetry):
        deliver_result(ctx, "b" * 24)
    for forged in (
        replace(actual, metadata=None, content={"delivery_operation": KEY}),
        replace(actual, tool_name="search_history"),
        replace(actual, content={"kind": UNKNOWN_RECEIPT}),
        replace(actual, content={"error": "MCP_RESULT_SIZE"}),
        replace(actual, outcome="failed"),
    ):
        ctx.messages = [ModelRequest([forged])]
        with pytest.raises(ModelRetry):
            deliver_result(ctx, KEY[:24])
    ctx.messages = raw
    for scope in (all_tools(root), replace(turn, offset=1)):
        ctx.deps = RunDeps(service, scope)
        with pytest.raises(ModelRetry):
            deliver_result(ctx, KEY[:24])


async def bind_receipt(session, child, result, *, wrapped=False):
    task = await session.get(Task, child.task_id)
    server = McpServer(
        id="ledger",
        owner_id=task.owner_id,
        name="ledger",
        enabled=False,
        encrypted_config="pinned",
        last_probe={"catalog_revision": "tested", "tools": [{"name": MCP}]},
    )
    grant = {**connection_grant(server), "tool_loading": "on-demand"}
    task.inputs.execution_spec = {**task.inputs.execution_spec, "mcps": [grant]}
    task.version.definition = {
        **task.version.definition,
        "mcps": [connection_grant(server)],
    }
    op = local_receipt(task, KEY, MCP, {}, result)
    if wrapped:
        op.receipt = {"result": {"mcp_result": result}, "mcp_wrapped": True}
    if task.inputs.request_body.get("delivery") == "structured":
        assert op.receipt
        op.receipt["result_digest"] = identity(op.receipt["result"])
    session.add_all([server, op])


async def settle(session, service, child, kind, key):
    return await finish(
        session, service, child, "succeeded", {"selection": {"kind": kind, "key": key}}
    )


@pytest.mark.parametrize("wrapped", [True, False])
async def test_structured_receipt_is_published_once_and_path_preserves_types(
    structured_family, tmp_path, wrapped
):
    service, root, child, peer = structured_family
    document: dict = {
        "items": [{"amount": 0, "flag": False, "detail": None, "code": "X-01"}]
    }
    if wrapped:
        document["error"] = "ordinary business value"
    else:
        document = {"mcp_result": document}
    path = ([] if wrapped else ["mcp_result"]) + ["items", 0]
    async with service.db.sessions.begin() as session:
        await bind_receipt(session, child, document, wrapped=wrapped)
    async with service.db.sessions() as session:
        await settle(session, service, child, "mcp", KEY)
        await session.flush()
        pending = await session.scalar(select(Artifact))
        assert pending
        identifier = pending.id
        await session.rollback()
    async with service.db.sessions.begin() as session:
        assert not await session.get(Artifact, identifier)
        assert await settle(session, service, child, "mcp", KEY) is None
    with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
        await task_result(service, peer, child.task_id, json_path=path)
    async with service.db.sessions.begin() as session:
        item = await session.get(Artifact, identifier)
        assert json.loads(await artifacts.verified_bytes(tmp_path, item)) == document
        assert item.task_id == child.task_id
        assert not await session.scalar(
            select(Delegation.collected_at).where(Delegation.target_id == child.task_id)
        )
    for key, expected in [
        ("amount", 0),
        ("flag", False),
        ("detail", None),
        ("code", "X-01"),
    ]:
        page = await invoke(
            service,
            root,
            "get_task_result",
            {"task_id": child.task_id, "json_path": path + [key]},
        )
        assert page["found"] and page["result"] == expected
        assert type(page["result"]) is type(expected)
        assert page["original"]["id"] == identifier
    assert not (
        await task_result(service, root, child.task_id, json_path=path + ["other"])
    )["found"]
    Path(item.path).write_bytes(b"tamper")
    with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
        await task_result(service, root, child.task_id)


@pytest.mark.parametrize("cause", ["changed", "missing", "unknown", "error", "unbound"])
async def test_bad_receipt_cannot_publish_a_download(family, cause):
    service, _, child, peer = family
    result = {
        "unknown": {"kind": UNKNOWN_RECEIPT},
        "error": {"error": "MCP_ERROR"},
    }.get(cause, {"items": [1, 2]})
    async with service.db.sessions.begin() as session:
        await bind_receipt(session, child, result)
    async with service.db.sessions.begin() as session:
        if cause == "changed":
            (await session.get(McpServer, "ledger")).encrypted_config = "new"
        if cause == "unbound":
            (await session.get(McpServer, "ledger")).last_probe = {"tools": []}
    with pytest.raises(ValueError):
        async with service.db.sessions.begin() as session:
            await settle(
                session, service, peer if cause == "missing" else child, "mcp", KEY
            )
    async with service.db.sessions() as session:
        assert not await session.scalar(select(Artifact))
        assert not (await session.get(Task, child.task_id)).outcome


async def test_input_copy_requires_grant_and_preserves_bom_crlf_and_binary(
    family, tmp_path
):
    service, root, child, peer = family
    content = b"\xef\xbb\xbfA,10\r\n\x00\xff"
    row = upload(tmp_path, content)
    row.owner_id = root.owner
    row.conversation_id = root.conversation_id
    grant = {"id": row.id, "name": row.name, "digest": row.digest}
    async with service.db.sessions.begin() as session:
        session.add(row)
        for token in (child, peer):
            task = await session.get(Task, token.task_id)
            task.inputs.execution_spec = {
                **task.inputs.execution_spec,
                "definition": {"tools": ["execution"]},
                "grants": [grant] if token == child else [],
            }
    with pytest.raises(ValueError):
        async with service.db.sessions.begin() as session:
            await settle(session, service, peer, "input", row.id)
    # A child-only grant has no valid source until the parent can share the file.
    with pytest.raises(ValueError, match="INPUT_REVOKED"):
        async with service.db.sessions.begin() as session:
            await settle(session, service, child, "input", row.id)
    async with service.db.sessions.begin() as session:
        parent = await session.get(Task, root.task_id)
        parent.inputs.request_body = {
            **parent.inputs.request_body,
            "input_ids": [row.id],
        }
        parent.inputs.execution_spec = {
            **parent.inputs.execution_spec,
            "grants": [grant],
        }
    async with service.db.sessions.begin() as session:
        await settle(session, service, child, "input", row.id)
    page = await task_result(service, root, child.task_id)
    assert page["result"] is None and page["original"]["id"] != row.id
    async with service.db.sessions() as session:
        item = await session.get(Artifact, page["original"]["id"])
        assert await artifacts.verified_bytes(tmp_path, item) == content


async def test_only_explicit_selectors_narrow_a_report(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(
            app, client, 1, prompt="不要只看第 2 行，请核对整份报价。"
        )
        report = "报价\n上海 42\n广州 38"
        async with service.db.sessions.begin() as session:
            await finish(session, service, child, "succeeded", {"summary": report})
        args = {"task_id": child.task_id}
        full = await invoke(service, root, "get_task_result", args)
        assert full["result"] == report
        row = await invoke(service, root, "get_task_result", {**args, "line": 2})
        assert row["result"] == "上海 42"
        match = await invoke(
            service, root, "get_task_result", {**args, "query": "广州"}
        )
        assert match["result"] == "广州 38"


def test_targeted_pages_do_not_guess_missing_or_duplicate_labels():
    doc = "title\nLine 01 | A\nLine 03 | C\nLine 03 | D\nLine 04 | B-91\nLine 05 | B-9"
    for line in (2, 3, 6):
        assert not result_page(doc, None, None, line=line)["found"]
    page = result_page(doc, None, 2000, line=4)
    assert page["result"] == "Line 04 | B-91" and page["next_offset"] is None
    assert result_page(doc, None, None, query="B-9")["result"] == "Line 05 | B-9"
    assert result_page("a\n第3批\nc", None, None, line=3)["result"] == "c"
    with pytest.raises(ModelRetry):
        result_page(doc, 0, None, line=1)


@pytest.mark.parametrize(
    "raw", ['{"a":1,"a":2}', '{"a":NaN}', '{"a":1e999}', "not json"]
)
def test_no_ambiguous_json_results(raw):
    with pytest.raises(ModelRetry):
        result_page(raw, None, None, json_path=["a"], source={"name": "data.json"})


async def test_present_selection_reuses_the_file_and_rejects_a_late_writer(
    family, tmp_path
):
    from orchmesh.platform.coordination import NoLongerActive
    from orchmesh.platform.lifecycle import stop_tree

    service, root, child, cancelled = family
    data = b"start\nsettled\nend"
    item = await artifacts.store(
        tmp_path, child.task_id, "publish", 0, "original.txt", data
    )
    raw = {"kind": "orchmesh.files.v1", "files": [item]}
    ctx = RunContext(
        model=StubModel(),
        usage=RunUsage(),
        messages=[ModelRequest([ToolReturnPart("present", raw, "present")])],
        deps=RunDeps(service, replace(all_tools(child), delivery="original")),
    )
    assert deliver_result(ctx, item["id"]) == Selection("present", item["id"])
    async with service.db.sessions.begin() as session:
        task = await session.get(Task, child.task_id)
        task.inputs.execution_spec = {
            **task.inputs.execution_spec,
            "definition": {"tools": ["execution"]},
        }
        session.add(local_receipt(task, "publish", "present", {}, raw))
        await stop_tree(session, service, await session.get(Task, cancelled.task_id))
    with pytest.raises(NoLongerActive):
        async with service.db.sessions.begin() as session:
            await settle(session, service, cancelled, "present", item["id"])
    async with service.db.sessions.begin() as session:
        await settle(session, service, child, "present", item["id"])
    page = await task_result(service, root, child.task_id, line=2)
    assert page["result"] == "settled"
    assert page["original"]["id"] == item["id"]
    async with service.db.sessions() as session:
        assert list(await session.scalars(select(Artifact.id))) == [item["id"]]
