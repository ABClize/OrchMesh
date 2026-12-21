"""Human decisions with real Pydantic AI + Harness and DBOS on temporary SQLite.

Run at the repository root with apps/server/.venv/bin/python -B. No provider,
application database, real workspace command, user data or external service.
"""

import asyncio
import tempfile
from collections import Counter
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID

from dbos import DBOS, SetWorkflowID
from fastapi import HTTPException
from orchmesh.platform import agent as platform
from orchmesh.platform import history, pauses, workspace_tools
from orchmesh.platform.coordination import Claim
from orchmesh.storage import PendingAction
from pydantic_ai import (
    Agent,
    ApprovalRequired,
    CallDeferred,
    DeferredToolRequests,
    DeferredToolResults,
    RunContext,
    Tool,
    ToolAnnotations,
    ToolApproved,
    ToolDenied,
    UserError,
    models,
)
from pydantic_ai.capabilities import HandleDeferredToolCalls
from pydantic_ai.durable_exec.dbos import DBOSDurability, resolve_external_event
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.ask_user import (
    DECLINED,
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    ask_user_result,
)
from pydantic_ai_harness.permissions import (
    PermissionDecision,
    PermissionRequest,
    PermissionRule,
    Permissions,
    approval_ask,
    approval_metadata,
    permission_requests,
    person_only_request,
)
from pytest import raises

QUESTIONS = {
    "questions": [
        {
            "header": "范围",
            "question": "报告面向谁？",
            "options": [{"label": "组内"}, {"label": "全员"}],
        },
        {
            "header": "附件",
            "question": "附哪些图？",
            "multi_select": True,
            "options": [{"label": "成本"}, {"label": "收入"}],
        },
    ]
}
ANSWER = {"范围": ["仅项目负责人"], "附件": ["成本", "收入"]}
TARGET = {"audience": "全员", "revision": 3}
EDITED = {**TARGET, "audience": "组内"}
RECEIPT = {"ticket": "R7"}
COUNTS: Counter[str] = Counter()
EFFECTS: list[tuple[str, int]] = []
TOKENS: asyncio.Queue[str] = asyncio.Queue()


@dataclass(frozen=True)
class Deps:
    token: Claim = Claim("task", "task", UUID(int=1), "conversation", 1)


def scripted(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    first = messages[0].parts[0]
    assert first.part_kind == "user-prompt"
    case = first.content
    if len(messages) > 1:
        return ModelResponse(parts=[TextPart("done")])
    question = ToolCallPart("ask_user_question", QUESTIONS, "q")
    if case == "mixed":
        return ModelResponse(
            parts=[
                ToolCallPart("inspect_report", {}, "read"),
                question,
                ToolCallPart("ticket", {}, "external"),
                ToolCallPart("share", TARGET, "approval"),
                ToolCallPart("conditional", {}, "inside"),
            ]
        )
    if case == "workspace":
        return ModelResponse(
            parts=[
                ToolCallPart("run_command", {"command": "echo probe"}, "cmd"),
                ToolCallPart("annotated", {}, "write"),
                ToolCallPart("blocked", {}, "deny"),
            ]
        )
    if case == "token":
        return ModelResponse(parts=[question])
    if case in ("proposal-A", "proposal-B"):
        args = EDITED if case == "proposal-A" else TARGET
        return ModelResponse(parts=[ToolCallPart("share", args, "same-id")])
    if case == "inline":
        return ModelResponse(parts=[question, ToolCallPart("annotated", {}, "write")])
    assert case == "managed"
    return ModelResponse(
        parts=[ToolCallPart("run_command", {"command": "echo probe"}, "cmd")]
    )


async def inspect_report() -> str:
    COUNTS["read"] += 1
    return "report"


async def ticket() -> None:
    COUNTS["ticket"] += 1
    raise CallDeferred(metadata={"source": "ticket-provider"})


async def share(ctx: RunContext[Deps], audience: str, revision: int) -> str:
    assert ctx.tool_call_approved
    EFFECTS.append((audience, revision))
    return f"{audience}/{revision}"


async def conditional(ctx: RunContext[Deps]) -> str:
    COUNTS["inside"] += 1
    if not ctx.tool_call_approved:
        raise ApprovalRequired(metadata={"reason": "确认后执行"})
    COUNTS["after"] += 1
    return "processed"


async def annotated() -> str:
    COUNTS["annotated"] += 1
    return "saved"


async def blocked() -> str:
    raise AssertionError("managed deny must run before this function")


async def fake_workspace(service, token, name, args, key):
    assert name == "run_command" and args == {"command": "echo probe"}
    COUNTS["command"] += 1
    return "simulated"


async def available(ctx: RunContext[Deps]) -> FunctionToolset[Deps]:
    spec = next(
        s for s in workspace_tools.catalog(True, False) if s["name"] == "run_command"
    )
    return FunctionToolset(
        [
            Tool(inspect_report, sequential=True),
            Tool(ticket, sequential=True),
            Tool(share, requires_approval=True, sequential=True),
            Tool(conditional, sequential=True),
            Tool(
                annotated, annotations=ToolAnnotations(read_only=False), sequential=True
            ),
            Tool(blocked, sequential=True),
            platform.tool(spec),
        ],
        id="authorized",
    )


async def receive_question(
    ctx: RunContext[Deps], request: AskUserRequest, token: str
) -> None:
    assert ctx.tool_call_id == "q" and len(request.questions) == 2
    TOKENS.put_nowait(token)


async def reject(request: PermissionRequest) -> PermissionDecision:
    assert request.call.tool_call_id == "write"
    return PermissionDecision(approved=False, reason="保留草稿")


def runtime(mode: str) -> Agent[Deps, str | DeferredToolRequests]:
    rules = [PermissionRule("deny", tools=["blocked"])]
    if mode == "managed":
        rules.append(PermissionRule("ask", tools=["run_command"]))
    caps: list[Any] = [
        DBOSDurability(parallel_execution_mode="sequential"),
        AskUser(answerer=receive_question, timeout=10)
        if mode == "token"
        else AskUser(answerer=None),
        Permissions("read-only", managed_rules=rules),
    ]
    if mode == "inline":
        caps.append(HandleDeferredToolCalls(approval_ask(reject)))
    return Agent(
        FunctionModel(scripted),
        name=f"human_{mode}",
        deps_type=Deps,
        capabilities=caps,
        toolsets=[DynamicToolset(available, per_run_step=False, id="catalog")],
        output_type=[str, DeferredToolRequests],
    )


RUNTIMES = {name: runtime(name) for name in ("basic", "managed", "token", "inline")}


@DBOS.workflow()
async def run(
    case: str, saved: bytes | None = None, results: DeferredToolResults | None = None
) -> bytes:
    agent = RUNTIMES.get(case, RUNTIMES["basic"])
    result = await agent.run(
        case if not saved else None,
        deps=Deps(),
        conversation=history.unpack(saved) if saved else None,
        deferred_tool_results=results,
    )
    if not result.conversation.deferred_tool_requests:
        assert result.output == "done"
    return history.pack(result.conversation)


def pending(data: bytes) -> DeferredToolRequests:
    requests = history.unpack(data).deferred_tool_requests
    assert requests
    return requests


def replies(data: bytes) -> dict[str, ToolReturnPart]:
    return {
        p.tool_call_id: p
        for m in history.unpack(data).messages
        for p in m.parts
        if isinstance(p, ToolReturnPart)
    }


def questions(requests: DeferredToolRequests) -> None:
    with raises(UserError, match="cannot be combined"):
        AskUser(answerer=None, timeout=1)
    with raises(ValueError, match="Unexpected approval"):
        platform.actions(requests)
    q = next(c for c in requests.calls if c.tool_call_id == "q")
    req = AskUserRequest.from_tool_call(q)
    assert req.id == "q"
    (action,) = platform.actions(DeferredToolRequests(calls=[q]))
    row = PendingAction(call_id=action.call_id, payload=action.payload)
    chosen = {"id": "附件", "selected": ["成本", "收入"]}
    custom = {"id": "范围", "custom": "仅项目负责人"}
    body = {"answers": [chosen, custom]}
    assert pauses.validate_answer(row, body)["result"] == ANSWER
    for wrong in [
        {"answers": [chosen]},
        {"answers": [chosen, chosen]},
        {"answers": [chosen, {"id": "范围", "selected": ["全员", "组内"]}]},
        {"answers": [chosen, {"id": "范围", "selected": ["外部"]}]},
        {"answers": [chosen, {**custom, "selected": ["全员"]}]},
        {"cancelled": True},
    ]:
        with raises(HTTPException) as caught:
            pauses.validate_answer(row, wrong)
        assert caught.value.status_code == 422
    assert ask_user_result(req, AskUserResponse(cancelled=True)) == DECLINED
    print("Form: single/custom + multi, six 422 cases, Harness decline supported")


async def mixed() -> None:
    saved = await run("mixed")
    req = pending(saved)
    assert req.kind("q") == "question" and req.kind("external") == "external"
    assert req.kind("approval") == req.kind("inside") == "approval"
    assert req.metadata["external"]["source"] == "ticket-provider"
    assert req.validated_args["approval"] == TARGET
    assert COUNTS == {"read": 1, "ticket": 1, "inside": 1} and not EFFECTS
    questions(req)
    with raises(ValueError, match="not in"):
        req.build_results(calls={"approval": "wrong"})
    with raises(ValueError, match="not in"):
        req.build_results(approvals={"other": True})
    with raises(ValueError, match="not in"):
        req.build_results(approvals={"external": True})
    part = req.build_results(calls={"q": ANSWER})
    rest = req.remaining(part)
    assert rest and len(rest.calls) == 1 and len(rest.approvals) == 2
    with raises(UserError, match="all deferred"):
        await run("mixed", saved, part)
    calls = {"q": ANSWER, "external": RECEIPT}
    part.update(
        rest.build_results(
            calls={"external": RECEIPT},
            approvals={"approval": ToolDenied("仅存草稿"), "inside": False},
            answered_by={"approval": "owner"},
        )
    )
    assert req.remaining(part) is None
    denied = replies(await run("mixed", saved, part))
    assert denied["q"].content == ANSWER and denied["external"].content == RECEIPT
    assert denied["approval"].outcome == denied["inside"].outcome == "denied"
    assert denied["approval"].content == "仅存草稿"
    assert denied["approval"].answered_by == "owner"
    assert COUNTS == {"read": 1, "ticket": 1, "inside": 1} and not EFFECTS
    print("Mixed: partial rejected, accumulated decisions accepted, denied bodies 0")

    approved = req.build_results(
        calls=calls,
        approvals={"approval": ToolApproved(override_args=EDITED), "inside": True},
    )
    for _ in range(2):
        with SetWorkflowID("edited-once"):
            done = await run("mixed", saved, approved)
            assert replies(done)["approval"].content == "组内/3"
            original = next(
                p
                for m in history.unpack(done).messages
                for p in m.parts
                if isinstance(p, ToolCallPart) and p.tool_call_id == "approval"
            )
            assert original.args_as_dict() == TARGET
    assert EFFECTS == [("组内", 3)]
    assert COUNTS == {"read": 1, "ticket": 1, "inside": 2, "after": 1}
    await run("mixed", saved, approved)
    assert EFFECTS == [("组内", 3)] * 2
    assert COUNTS == {"read": 1, "ticket": 1, "inside": 3, "after": 2}
    incomplete = req.build_results(
        calls=calls,
        approvals={
            "approval": ToolApproved(override_args={"audience": "组内"}),
            "inside": False,
        },
    )
    bad = replies(await run("mixed", saved, incomplete))
    assert bad["approval"].outcome == "retried" and len(EFFECTS) == 2
    print("Override: 全员 to 组内. Same workflow 1, fresh 2. Partial edit retried")

    # Direct construction skips build_results. External results can look like
    # success for an approval, without the approved function ever running.
    wrong = DeferredToolResults(
        calls={**calls, "approval": "not-a-receipt"}, approvals={"inside": False}
    )
    wrong_reply = replies(await run("mixed", saved, wrong))
    assert wrong_reply["approval"].content == "not-a-receipt"
    assert wrong_reply["approval"].outcome == "success" and len(EFFECTS) == 2
    with raises(UserError, match="already executed"):
        await run(
            "mixed",
            saved,
            DeferredToolResults(
                calls={**calls, "read": "replace"}, approvals=approved.approvals
            ),
        )
    again = pending(await run("mixed", saved))
    assert again.kind("external") == "external"
    assert COUNTS == {"read": 1, "ticket": 2, "inside": 4, "after": 2}
    print("Raw calls: false success. No results: repeated ticket + conditional")
    # This builder checks the key and channel, not the meaning of an answer.
    invalid = {"范围": ["不存在的选项"]}
    unvalidated = req.build_results(
        calls={**calls, "q": invalid}, approvals=part.approvals
    )
    assert replies(await run("mixed", saved, unvalidated))["q"].content == invalid


async def cross_pause() -> None:
    first = await run("proposal-A")
    second = await run("proposal-B")
    assert (
        history.unpack(first).conversation_id != history.unpack(second).conversation_id
    )
    assert pending(first).validated_args["same-id"] == EDITED
    assert pending(second).validated_args["same-id"] == TARGET
    # Deliberate host error: the decision belonged to A but is given to B.
    misplaced = pending(first).build_results(approvals={"same-id": True})
    result = await run("proposal-B", second, misplaced)
    assert replies(result)["same-id"].content == "全员/3"
    assert EFFECTS[-1] == ("全员", 3)
    print("Different histories: same call ID let A's approval execute B's plan")


async def permissions() -> None:
    saved = await run("workspace")
    req = pending(saved)
    (asked,) = permission_requests(req)
    assert asked.action == "tool" and asked.call.tool_call_id == "write"
    assert COUNTS["command"] == 1 and not COUNTS["annotated"]
    assert replies(saved)["deny"].outcome == "denied"
    assert replies(saved)["cmd"].content == "simulated"
    await run("workspace", saved, req.build_results(approvals={"write": True}))
    assert COUNTS["command"] == COUNTS["annotated"] == 1
    print("read-only: real platform tool reached stub, annotation held, deny stopped")

    saved = await run("managed")
    req = pending(saved)
    assert req.kind("cmd") == "approval" and person_only_request(req.metadata["cmd"])
    assert not permission_requests(req) and COUNTS["command"] == 1
    for who in (None, "agent", "person"):
        answer = req.build_results(
            approvals={"cmd": True},
            answered_by={"cmd": "owner"},
            metadata={"cmd": approval_metadata(who)} if who else None,
        )
        done = await run("managed", saved, answer)
        if who == "agent":
            assert pending(done).kind("cmd") == "approval"
        else:
            assert replies(done)["cmd"].outcome == (
                "success" if who == "person" else "denied"
            )
    assert COUNTS["command"] == 2
    print("Managed: answered_by alone denied, agent held, person ran once")


async def handlers() -> None:
    held = await run("inline")
    req = pending(held)
    assert req.kind("q") == "question" and not req.approvals
    assert replies(held)["write"].outcome == "denied"
    assert "保留草稿" in str(replies(held)["write"].content)
    done = await run("inline", held, req.build_results(calls={"q": DECLINED}))
    assert replies(done)["q"].content == DECLINED
    assert replies(done)["write"].outcome == "denied"
    print("Inline approval_ask: denied annotated call, remaining question resumed")

    async with asyncio.timeout(20):
        active = asyncio.create_task(run("token"))
        token = await TOKENS.get()
        assert not active.done()
        response = AskUserResponse(
            answers=(
                AskUserAnswer(header="范围", custom_answer="仅项目负责人"),
                AskUserAnswer(header="附件", selected=("成本", "收入")),
            )
        )
        await resolve_external_event(token, response)
        await resolve_external_event(token, AskUserResponse(cancelled=True))
        done = await active
        assert replies(done)["q"].content == ANSWER
    print("DBOS token: workflow awaited external response, first answer won")


async def main() -> None:
    print(
        {
            name: version(name)
            for name in ("pydantic-ai-slim", "pydantic-ai-harness", "dbos")
        }
    )
    with tempfile.TemporaryDirectory() as directory:
        DBOS(
            config={
                "name": "human_ai_probe",
                "system_database_url": f"sqlite:///{Path(directory) / 'dbos.sqlite'}",
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        DBOS.launch()
        try:
            await mixed()
            await cross_pause()
            await permissions()
            await handlers()
        finally:
            DBOS.destroy()


if __name__ == "__main__":
    with (
        models.override_allow_model_requests(False),
        patch.object(platform, "current", return_value=object()),
        patch.object(workspace_tools, "invoke", fake_workspace),
    ):
        asyncio.run(main())
