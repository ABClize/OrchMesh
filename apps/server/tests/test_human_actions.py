"""The model can propose a tool call. Only the owner can authorize that exact effect."""

from contextlib import aclosing
from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import authenticated
from pydantic_ai import ApprovalRequired, DeferredToolRequests, ModelRetry, RunContext
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.usage import RunUsage
from scenarios import admit, configure, start
from sqlalchemy import select
from test_mcp_runtime import endpoint
from toolkit import all_tools, invoke, toolset

from orchmesh.platform.coordination import NoLongerActive
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.lifecycle import advance, confirm_stop, stop_tree
from orchmesh.platform.pauses import deferred_actions, pause
from orchmesh.platform.remote_tools import discover, profiles
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Operation, PendingAction, Task, now_utc


@pytest.fixture
async def proposal(app):
    manager = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, methods),
    ):
        manager.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        # Neither an allowed network origin nor a tool on a different path
        # grants permission to invoke this specific remote tool.
        manager.settings.mcp_trusted_tools = {url + "/other": ["get_marker"]}
        server = (
            await client.post(
                "/api/mcp",
                json={
                    "name": "journal",
                    "url": url,
                    "token": "local-mcp-acceptance-token",
                    "headers": {"X-Acceptance-Key": "header-proof"},
                },
            )
        ).json()["id"]
        await client.put(
            f"/api/mcp/{server}/state", json={"id": server, "enabled": True}
        )
        _, cid, tid = await admit(manager, client)
        token = await start(manager, tid)
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
            configs = await profiles(session, manager.settings, task)
        ([spec], _) = await discover(configs, manager.settings)
        turn = replace(all_tools(token), external=(spec,))
        args = {"value": "one"}
        name = spec["name"]
        before = methods.copy()
        with pytest.raises(ModelRetry):
            await invoke(manager, token, name, {"value": 0}, turn=turn)
        for invalid in ("x" * 16001, "abc\u202edef"):
            with pytest.raises(PlatformToolError, match="APPROVAL_PREVIEW"):
                await invoke(manager, token, name, {"value": invalid}, turn=turn)
        with pytest.raises(ApprovalRequired) as deferred:
            await invoke(manager, token, name, args, "ship", turn=turn)
        assert methods == before and not effects
        batch = DeferredToolRequests(
            approvals=[ToolCallPart(name, args, "ship")],
            metadata={"ship": deferred.value.metadata},
        )
        async with manager.db.sessions.begin() as session:
            pid = await pause(session, token, deferred_actions(batch))
        snapshot = (await client.get(f"/api/conversations/{cid}")).json()
        (row,) = snapshot["pending_actions"][0]["actions"]
        assert row["kind"] == "approval" and row["arguments"] == '{"value": "one"}'
        assert row["host"] == url.split("/")[2]
        for secret in (
            "acceptance-token",
            "header-proof",
            "fingerprint",
            "operation_id",
        ):
            assert secret not in str(row)
        yield manager, client, token, pid, spec, effects


@pytest.mark.parametrize("note", [None, "只核对，不登记。", '已确认订单。\n"再发一次"'])
async def test_owner_denial_is_not_a_missing_permission(proposal, note):
    import json

    manager, client, token, pid, _, effects = proposal
    answer = {"kind": "approval", "approved": False}
    if note is not None:
        answer["reason"] = note
    payload = {"pause_id": pid, "call_id": "ship", "answer": answer}
    path = f"/api/tasks/{token.task_id}/answers"
    assert (await client.post(path, json=payload)).status_code == 200
    async with manager.db.sessions.begin() as session:
        resumed = await advance(session, manager, token.task_id, pid)
    decision = resumed.results["ship"]
    assert not decision.approved and not effects
    assert decision.denial_message.startswith("用户已在审批卡上拒绝此次操作。")
    if note:
        assert decision.denial_message.endswith(json.dumps(note, ensure_ascii=False))
        assert "\n" not in decision.denial_message


async def approve(proposal):
    manager, client, token, pid, spec, _ = proposal
    data = {
        "pause_id": pid,
        "call_id": "ship",
        "answer": {"kind": "approval", "approved": True},
    }
    path = f"/api/tasks/{token.task_id}/answers"
    assert (await client.post(path, json=data)).status_code == 200
    async with manager.db.sessions.begin() as session:
        resumed = await advance(session, manager, token.task_id, pid)
    decision = resumed.results["ship"]
    assert decision.approved
    turn = replace(all_tools(resumed.token), external=(spec,))
    ctx = RunContext(
        deps=RunDeps(manager, turn),
        model=StubModel(),
        usage=RunUsage(),
        tool_call_id="ship",
        tool_name=spec["name"],
        tool_call_approved=True,
        tool_call_metadata={"pause_id": pid, "operation_id": decision.operation_id},
    )
    return ctx


async def dispatch(ctx, value="one"):
    group = toolset(ctx.deps.turn)
    tool = (await group.get_tools(ctx))[ctx.tool_name]
    return await group.call_tool(ctx.tool_name, {"value": value}, ctx, tool)


async def test_approval_is_bound_to_validated_args_call_and_single_operation(
    proposal, app
):
    manager, _, token, pid, _, effects = proposal
    async with aclosing(await authenticated(app, "two@example.com")) as other:
        response = await other.post(
            f"/api/tasks/{token.task_id}/answers",
            json={
                "pause_id": pid,
                "call_id": "ship",
                "answer": {"kind": "approval", "approved": True},
            },
        )
        assert response.status_code == 404
    ctx = await approve(proposal)
    for alternate in (
        replace(ctx, tool_call_id="another"),
        replace(ctx, tool_call_metadata={**ctx.tool_call_metadata, "pause_id": "old"}),
        replace(
            ctx, tool_call_metadata={**ctx.tool_call_metadata, "operation_id": "wrong"}
        ),
    ):
        with pytest.raises(PlatformToolError, match="APPROVAL_INVALID"):
            await dispatch(alternate)
    with pytest.raises(PlatformToolError, match="APPROVAL_INVALID"):
        await dispatch(ctx, "different")
    assert effects == []
    first = await dispatch(ctx)
    assert await dispatch(ctx) == first and effects == ["one"]
    async with manager.db.sessions() as session:
        op = (await session.scalars(select(Operation))).one()
        assert op.operation_id == ctx.tool_call_metadata["operation_id"] and op.receipt
    # Expiration cannot turn an already consumed grant into a blanket denial.
    async with manager.db.sessions.begin() as session:
        action = await session.get(PendingAction, (token.task_id, pid, "ship"))
        action.deadline = now_utc() - timedelta(seconds=1)
    with pytest.raises(ApprovalRequired):
        await dispatch(
            replace(
                ctx,
                tool_call_id="new",
                tool_call_approved=False,
                tool_call_metadata=None,
            )
        )
    assert effects == ["one"]


async def test_deadline_checked_again_between_catalog_and_intent(proposal, monkeypatch):
    manager, _, token, pid, _, effects = proposal
    ctx = await approve(proposal)
    original = MCPToolset.list_tools

    async def expire(server):
        declarations = await original(server)
        async with manager.db.sessions.begin() as session:
            action = await session.get(PendingAction, (token.task_id, pid, "ship"))
            action.deadline = now_utc() - timedelta(seconds=1)
        return declarations

    monkeypatch.setattr(MCPToolset, "list_tools", expire)
    with pytest.raises(PlatformToolError, match="APPROVAL_INVALID"):
        await dispatch(ctx)
    async with manager.db.sessions() as session:
        assert await session.scalar(select(Operation)) is None
    assert not effects
    with pytest.raises(PlatformToolError, match="APPROVAL_DENIED"):
        await dispatch(
            replace(
                ctx,
                tool_call_id="retry",
                tool_call_approved=False,
                tool_call_metadata=None,
            )
        )
    assert not effects


async def test_stop_after_grant_and_before_dispatch_revokes_writer(proposal):
    manager, client, token, _, _, effects = proposal
    ctx = await approve(proposal)
    async with manager.db.sessions.begin() as session:
        await stop_tree(session, manager, await session.get(Task, token.task_id))
    with pytest.raises(NoLongerActive):
        await dispatch(ctx)
    assert not effects
    async with manager.db.sessions.begin() as session:
        await confirm_stop(session, manager, token.task_id)
    response = await client.get(f"/api/tasks/{token.task_id}")
    assert response.json()["notices"] == []


async def test_stopped_approved_call_shows_receipt_without_returning_its_data(
    proposal, app
):
    manager, client, token, _, spec, effects = proposal
    ctx = await approve(proposal)
    await dispatch(ctx)
    assert effects == ["one"]
    path = f"/api/conversations/{token.conversation_id}"
    assert not (await client.get(path)).json()["notices"]
    async with manager.db.sessions.begin() as session:
        await stop_tree(session, manager, await session.get(Task, token.task_id))
    async with manager.db.sessions.begin() as session:
        await confirm_stop(session, manager, token.task_id)
    snapshot = (await client.get(path)).json()
    assert not snapshot["pending_actions"]
    (notice,) = snapshot["notices"]
    assert notice["receipt_recorded"] and notice["tool"] == spec["name"]
    assert notice["operation_id"] == ctx.tool_call_metadata["operation_id"]
    assert not {"arguments", "receipt", "result", "host"} & set(notice)
    task_path = f"/api/tasks/{token.task_id}"
    detail = (await client.get(task_path)).json()
    assert detail["notices"] == [notice]
    assert detail["status"] == "cancelled" and not detail["actions"]
    async with aclosing(await authenticated(app, "two@example.com")) as other:
        assert (await other.get(task_path)).status_code == 404
        assert (await other.get(path)).status_code == 404


def test_unverified_calls_cannot_be_approved_as_workflow_actions():
    for name in ("write", "mcp__fake"):
        with pytest.raises(ValueError):
            deferred_actions(
                DeferredToolRequests(approvals=[ToolCallPart(name, {}, "ship")])
            )


def test_local_unknown_is_distinct_from_a_command_error():
    from pydantic_ai.messages import ToolReturnPart

    from orchmesh.platform.operations import unknown_result
    from orchmesh.platform.transcript import result

    message = result(ToolReturnPart("run_command", unknown_result(), "run"), None)
    assert message["isError"] and message["isUnknown"]
    failed = result(ToolReturnPart("run_command", {"exit_code": 1}, "run"), None)
    assert failed["isError"] and "isUnknown" not in failed


async def test_grant_revoked_while_waiting_for_direct_response(proposal, monkeypatch):
    manager, _, token, _, _, effects = proposal
    ctx = await approve(proposal)
    from orchmesh.storage import McpServer

    original = MCPToolset.direct_call_tool

    async def revoke(server, *args, **kwargs):
        await original(server, *args, **kwargs)
        async with manager.db.sessions.begin() as session:
            connection = (await session.scalars(select(McpServer))).one()
            connection.enabled = False
        return {"reference": "DO-NOT-DISCLOSE"}

    monkeypatch.setattr(MCPToolset, "direct_call_tool", revoke)
    result = await dispatch(ctx)
    assert result["error"] == "MCP_RESULT_REVOKED" and effects == ["one"]
    async with manager.db.sessions() as session:
        operation = await session.get(
            Operation, (token.task_id, result["operation_id"])
        )
        assert operation.receipt == {"result": result}
        assert "DO-NOT-DISCLOSE" not in str(operation.receipt)
    with pytest.raises(PlatformToolError, match="MCP_REVOKED"):
        await dispatch(ctx)
    assert effects == ["one"]
