"""One Pydantic AI agent, bound to immutable application data for each turn."""

from dataclasses import replace

from pydantic_ai import (
    Agent,
    Conversation,
    DeferredToolRequests,
    ModelResolutionContext,
    TextOutput,
    ToolApproved,
    ToolDenied,
    ToolOutput,
    UnexpectedModelBehavior,
)
from pydantic_ai.capabilities import AbstractCapability, ResolveModelId
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.usage import UsageLimits
from pydantic_ai_harness import AskUser

from ..models import resolve_provider
from . import tools, transcript
from .context import cost, window
from .context_model import ContextModel
from .delivery import DeliveryFailure, deliver_result, mcp_response, report
from .dependencies import RunDeps
from .interactions import ApprovalDecision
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
    model = resolve_provider(app.http, profile, route["reasoning"])
    return ContextModel(model, ctx.deps)


class InspectRequest(AbstractCapability[RunDeps]):
    async def prepare_model_request(self, ctx, request_context):
        from pydantic_ai.messages import ModelRequest

        if ctx.messages and isinstance(ctx.messages[-1], ModelRequest):
            last = ctx.messages[-1]
            if ctx.deps.turn.report:
                request_context = replace(
                    request_context,
                    model_request_parameters=replace(
                        request_context.model_request_parameters,
                        function_tools=[],
                        native_tools=[],
                        deferred_capabilities=[],
                        deferred_capability_ids=set(),
                        may_add_deferred_tools=False,
                    ),
                )
            # A deferred tool is withheld until the serving model resolves how
            # it is revealed. Inspect that projection without mutating the request.
            _, params = request_context.model.prepare_request(
                request_context.model_settings, request_context.model_request_parameters
            )
            tools_for_request = [*params.declared_function_tools, *params.output_tools]
            turn = ctx.deps.turn
            view = window(
                turn.model,
                request_context.messages,
                tools_for_request,
                turn.offset,
                turn.material,
                report=turn.report,
            )
            omitted = turn.history_base + turn.history_positions.get(
                view.start, view.start
            )
            last.metadata = {
                **(last.metadata or {}),
                # Keep the trigger in the audit log. A later turn must also
                # recognize a real user who happens to type the same words.
                **({"orchmesh_report": True} if turn.report else {}),
                "orchmesh_tools": [d.name for d in tools_for_request],
                "orchmesh_context": {
                    "policy": "v2.11",
                    "check_history_at_send": turn.builtin.recall,
                    "estimated_message_tokens_before_context": cost(view.messages),
                    "tight": view.tight,
                    "retain_short_evidence": not view.tight,
                    "reference_data": bool(turn.material),
                    "check_preferences_at_send": turn.builtin.memory,
                },
                **({"orchmesh_history_from": omitted} if omitted else {}),
            }
            if view.messages is not request_context.messages:
                return replace(request_context, messages=view.messages)
        return request_context

    async def after_model_request(self, ctx, *, request_context, response):
        # Pydantic AI's graceful strategy splits function batches at output tools.
        # Operation keys and pending actions both rely on response-wide call IDs.
        calls = response.tool_calls
        if calls and ctx.deps.turn.report:
            raise UnexpectedModelBehavior("A background review cannot call tools")
        if len({call.tool_call_id for call in calls}) != len(calls):
            raise UnexpectedModelBehavior("Duplicate tool call ID in one response")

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
        if not answers or pending is None:
            raise ValueError("Unexpected deferred batch")
        calls = answers.copy()
        approvals = {}
        metadata = {}
        for call in pending.approvals:
            cid = call.tool_call_id
            decision = calls.pop(cid, None)
            proposal = pending.metadata.get(cid, {}).get("proposal", {})
            if (
                not isinstance(decision, ApprovalDecision)
                or decision.operation_id != proposal.get("operation_id")
                or call.tool_name != proposal.get("tool")
            ):
                raise ValueError("Approval does not match the pending tool")
            if decision.approved:
                approvals[cid] = ToolApproved()
                metadata[cid] = {
                    "pause_id": decision.pause_id,
                    "operation_id": decision.operation_id,
                }
            else:
                approvals[cid] = ToolDenied(
                    "请不要重复请求同一操作。" + decision.denial_message
                )
        if any(isinstance(value, ApprovalDecision) for value in calls.values()):
            raise ValueError("Unexpected approval decision")
        for call in pending.calls:
            cid = call.tool_call_id
            key = pending.metadata.get(cid, {}).get("operation_id")
            if key and cid in calls and call.tool_name.startswith("mcp__"):
                calls[cid] = mcp_response(turn.delivery, key, calls[cid])
        results = pending.build_results(
            calls=calls, approvals=approvals, metadata=metadata
        )
        if pending.remaining(results) is not None:
            raise ValueError("Incomplete deferred batch")

    # Only the selected final form can end the run. Deferred calls are
    # intermediate work and remain available in every mode, including replay.
    output = None
    if turn.delivery == "report":
        output = [TextOutput(report), DeferredToolRequests]
    elif turn.delivery in ("original", "structured"):
        output = [
            ToolOutput(deliver_result, name="deliver_result"),
            ToolOutput(DeliveryFailure, name="cannot_deliver"),
            DeferredToolRequests,
        ]
    return await runtime.run(
        turn.prompt if results is None else None,
        conversation=conversation,
        output_type=output,
        deferred_tool_results=results,
        deps=RunDeps(app, turn),
        # AgentSpec would compile {{...}} in author text against RunDeps.
        instructions=turn.instructions,
        timeout=turn.timeout,
        usage_limits=UsageLimits(request_limit=turn.request_limit),
    )
