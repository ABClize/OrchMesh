"""One Pydantic AI agent, bound to immutable application data for each turn."""

from dataclasses import replace

from pydantic_ai import (
    Agent,
    Conversation,
    DeferredToolRequests,
    ModelResolutionContext,
)
from pydantic_ai.capabilities import AbstractCapability, ResolveModelId
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.usage import UsageLimits
from pydantic_ai_harness import AskUser

from ..models import resolve_provider
from . import tools, transcript
from .context import fit_history
from .dependencies import RunDeps
from .tasks import Tasks
from .turn import Turn

MODEL_ALIAS = "orchmesh:task"


def resolve(ctx: ModelResolutionContext[RunDeps], model_id: str):
    app = ctx.deps.app
    route = ctx.deps.turn.model
    if model_id != MODEL_ALIAS:
        raise ValueError("Unexpected model")
    profile = app.settings.resolve_model(route["key"])
    if profile.snapshot(route["reasoning"]) != route:
        raise ValueError("The model endpoint changed during a turn")
    return resolve_provider(app.http, profile, route["reasoning"])


class InspectRequest(AbstractCapability[RunDeps]):
    async def prepare_model_request(self, ctx, request_context):
        from pydantic_ai.messages import ModelRequest

        if ctx.messages and isinstance(ctx.messages[-1], ModelRequest):
            last = ctx.messages[-1]
            # A deferred tool is withheld until the serving model resolves how
            # it is revealed. Inspect that projection without mutating the request.
            _, params = request_context.model.prepare_request(
                request_context.model_settings, request_context.model_request_parameters
            )
            tools_for_request = list(params.declared_function_tools)
            start = fit_history(
                ctx.deps.turn.model,
                request_context.messages,
                tools_for_request,
                ctx.deps.turn.offset,
            )
            omitted = ctx.deps.turn.history_base + start
            last.metadata = {
                **(last.metadata or {}),
                "orchmesh_tools": [d.name for d in tools_for_request],
                **({"orchmesh_history_from": omitted} if omitted else {}),
            }
            if start:
                return replace(
                    request_context, messages=request_context.messages[start:]
                )
        return request_context

    async def after_model_request(self, ctx, *, request_context, response):
        # The public stream omits private reasoning. Only use its first visible
        # event if it falls inside this response's recorded request interval.
        live = ctx.deps.app.live.get(ctx.deps.turn.token.task_id)
        if live and response.request_timestamp:
            seen = live[-1].get("timestamp")
            if type(seen) is int and seen >= transcript.milliseconds(
                response.request_timestamp
            ):
                response.metadata = {
                    **(response.metadata or {}),
                    "orchmesh_visible": seen,
                }
        return response


def build() -> Agent[RunDeps, str | DeferredToolRequests]:
    return Agent(
        model=MODEL_ALIAS,
        name="orchmesh_assistant",
        deps_type=RunDeps,
        capabilities=[
            ResolveModelId(resolve),
            DBOSDurability(
                parallel_execution_mode="sequential",
                event_stream_handler=transcript.stream,
                model_step_config={"preemptible": True},
                mcp_step_config={"retries_allowed": False, "preemptible": True},
            ),
            AskUser(answerer=None),
            *tools.capabilities(),
            InspectRequest(),
        ],
        output_type=[str, DeferredToolRequests],
    )


async def run(
    runtime: Agent[RunDeps, str | DeferredToolRequests],
    app: Tasks,
    turn: Turn,
    conversation: Conversation,
    answers: dict | None,
):
    results = None
    pending = conversation.deferred_tool_requests
    if answers is not None or pending is not None:
        if not answers or pending is None or pending.approvals:
            raise ValueError("Unexpected deferred batch")
        results = pending.build_results(calls=answers)
        if pending.remaining(results) is not None:
            raise ValueError("Incomplete deferred batch")

    return await runtime.run(
        turn.prompt if results is None else None,
        conversation=conversation,
        deferred_tool_results=results,
        deps=RunDeps(app, turn),
        instructions=turn.instructions,
        timeout=turn.timeout,
        usage_limits=UsageLimits(request_limit=turn.request_limit),
    )
