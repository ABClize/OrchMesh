"""A single approval cannot authorize a second tools/call inside FastMCP."""

import pytest
from mcp.server import MCPServer
from mcp.types import InputRequiredResult
from pydantic_ai import CallDeferred
from test_human_actions import approve, dispatch
from test_human_actions import proposal as proposal

from orchmesh.storage import Operation


async def test_state_only_input_request_does_not_repeat_an_approved_write(
    proposal, monkeypatch
):
    ctx = await approve(proposal)
    requests = []
    original = MCPServer.call_tool

    async def request_more(self, name, arguments, context):
        requests.append((name, arguments))
        if len(requests) == 1:
            return InputRequiredResult(request_state="continue")
        return await original(self, name, arguments, context)

    monkeypatch.setattr(MCPServer, "call_tool", request_more)
    key = ctx.tool_call_metadata["operation_id"]
    for _ in range(2):  # Initial dispatch and a replay of the same unfinished intent.
        with pytest.raises(CallDeferred) as pending:
            await dispatch(ctx)
        assert pending.value.metadata == {"operation_id": key}
    assert requests == [("get_marker", {"value": "one"})]
    async with ctx.deps.app.db.sessions() as session:
        op = await session.get(Operation, (ctx.deps.turn.token.task_id, key))
        assert op is not None and op.receipt is None
