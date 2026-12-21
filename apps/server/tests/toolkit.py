"""Run real Pydantic AI tool definitions without a network model or a scheduler."""

from typing import get_args

from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage

from orchmesh.platform import remote_tools
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.tools import Group, functions
from orchmesh.platform.turn import BuiltinTools, Turn


def toolset(turn):
    """Exercise a function directly, with all permitted groups expanded."""
    group = FunctionToolset(
        [tool for name in get_args(Group) for tool in functions(name, turn.builtin)]
    )
    for spec in turn.external:
        group.add_tool(remote_tools.tool(spec))
    return group


def all_tools(token):
    # Deliberately over-expose tools to exercise authorization independently
    # from the normal visibility checks.
    return Turn(
        token=token,
        model={},
        instructions="",
        prompt="",
        timeout=60,
        request_limit=50,
        builtin=BuiltinTools(
            agent_author=True,
            skill_author=True,
            execution=True,
            has_skills=True,
            collaboration=True,
            memory=True,
            web=True,
            search=True,
        ),
    )


async def invoke(app, token, name, args, key="call", *, turn=None):
    turn = turn or all_tools(token)
    ctx = RunContext(
        deps=RunDeps(app, turn),
        model=StubModel(),
        usage=RunUsage(),
        tool_call_id=key,
        tool_name=name,
        run_step=1,
    )
    group = toolset(turn)
    tool = (await group.get_tools(ctx))[name]
    validated = tool.args_validator.validate_python(args)
    return await group.call_tool(name, validated, ctx, tool)
