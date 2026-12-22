"""One model response must have an unambiguous execution plan before any writes."""

import json
from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, Conversation, RunContext, UnexpectedModelBehavior
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset

from orchmesh.platform import agent
from orchmesh.platform.dependencies import RunDeps, operation_key
from orchmesh.platform.turn import Turn


@pytest.fixture(scope="module", params=["direct", "streaming"])
def runtime(request):
    if request.param == "streaming":
        # The service registers DBOSDurability and a streaming transcript handler.
        # Recovery inside an actual DBOS workflow belongs in service acceptance.
        return agent.build(), True
    return Agent(deps_type=RunDeps, capabilities=[agent.InspectRequest()]), False


def write(call_id):
    return ToolCallPart("send", {}, call_id)


def finish(call_id):
    return ToolCallPart("cannot_deliver", {"reason": "unavailable"}, call_id)


async def execute(runtime, batches, effects):
    responses = iter(batches)

    async def send(ctx: RunContext[RunDeps]):
        effects.append(operation_key(ctx))
        return "ok"

    def tools(ctx):
        return FunctionToolset([send])

    async def respond(messages, info):
        return ModelResponse(next(responses))

    async def chunks(messages, info):
        for index, call in enumerate(next(responses)):
            yield {
                index: DeltaToolCall(
                    call.tool_name,
                    json.dumps(call.args),
                    tool_call_id=call.tool_call_id,
                )
            }

    runner, streaming = runtime
    model = (
        FunctionModel(stream_function=chunks) if streaming else FunctionModel(respond)
    )
    turn = Turn(
        token=SimpleNamespace(task_id="child", root_id="root", turn_id="child/1"),
        model={"context_window": 8192},
        instructions="",
        prompt="test",
        timeout=10,
        request_limit=4,
        delivery="original",
    )
    app = SimpleNamespace(live={})
    with runner.override(model=model, toolsets=[DynamicToolset(tools, id="fixture")]):
        return await agent.run(runner, app, turn, Conversation(), None)


@pytest.mark.parametrize(
    "batch",
    [
        [write("same"), finish("same")],
        [write("same"), finish("end"), write("same")],
        [write("ok"), finish("end"), write("same"), write("same")],
    ],
)
async def test_split_response_cannot_write_before_id_validation(runtime, batch):
    effects = []
    with pytest.raises(UnexpectedModelBehavior):
        await execute(runtime, [batch], effects)
    assert effects == []


async def test_next_response_may_repeat_call_id(runtime):
    effects = []
    await execute(runtime, [[write("same")], [write("same")], [finish("end")]], effects)
    assert len(effects) == len(set(effects)) == 2
