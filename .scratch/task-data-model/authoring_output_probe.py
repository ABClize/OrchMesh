"""FunctionModel and DBOS on disposable SQLite. No application database or network."""

import asyncio
import os
import tempfile
from importlib.metadata import version
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from dbos import DBOS, SetWorkflowID
from orchmesh.platform import agent as platform
from orchmesh.platform import history, pauses, tools
from orchmesh.platform.catalog import Definition, SkillBinding
from orchmesh.platform.coordination import Claim
from orchmesh.storage import PendingAction
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_ai import (
    Agent,
    DeferredToolRequests,
    DeferredToolResults,
    ModelRetry,
    RunContext,
    Tool,
    ToolApproved,
    models,
)
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.exceptions import CallDeferred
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
from pytest import raises

SAVE = "save_agent_draft"
PUBLISH = "publish_trial"
REQUEST = "request_publication"
NEW = {"name": "报价", "instructions": "列出含税单价", "tools": ["web"]}
BAD = {**NEW, "skills": [{"id": "s", "revision": "r1", "admin": True}]}
EDIT = {"id": "A", "expected_revision": 1, "name": "报价助手"}
TARGET = {"agent_id": "A", "trial_task_id": "T42", "expected_revision": 17}
OTHER = {**TARGET, "trial_task_id": "T43", "expected_revision": 18}
INVALID = {**TARGET, "expected_revision": "17"}
QUESTION = {
    "questions": [
        {
            "header": "报价",
            "question": "是否含税？",
            "options": [{"label": "含税"}, {"label": "不含税"}],
        }
    ]
}


class StrictSkill(SkillBinding):
    model_config = ConfigDict(extra="forbid", strict=True)


class Change(BaseModel):
    """A small subset of the proposed patch fields for the probe only."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id: str | None = Field(None, min_length=1)
    expected_revision: int | None = Field(None, ge=1)
    name: str | None = Field(None, min_length=1, max_length=120)
    instructions: str | None = Field(None, min_length=1, max_length=32000)
    skills: list[StrictSkill] | None = None
    tools: list[Literal["execution", "web", "collaboration"]] | None = None

    @model_validator(mode="after")
    def check_patch(self) -> Self:
        fields = self.model_fields_set
        if any(getattr(self, key) is None for key in fields):
            raise ValueError("Omit unchanged fields, use [] to clear.")
        if self.id is None:
            if self.expected_revision or not self.name or not self.instructions:
                raise ValueError("Create with name and instructions.")
        elif not self.expected_revision or not fields - {"id", "expected_revision"}:
            raise ValueError("Edit by revision with at least one change.")
        return self


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    agent_id: str = Field(min_length=1)
    trial_task_id: str = Field(min_length=1)
    expected_revision: int = Field(ge=1)


def returned(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [
        part
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]


async def existing_schema() -> None:
    source = next(d for d in tools.definitions(agent_author=True) if d["name"] == SAVE)
    schema = platform.object_schema(source["parameters"])
    assert (
        not schema["required"] and "enum" not in schema["properties"]["tools"]["items"]
    )
    turn = platform.Turn(
        Claim("task", "task", UUID(int=1), "chat", 1),
        {},
        "",
        "",
        [{"name": SAVE, "schema": schema, "description": source["description"]}],
        0,
        60,
        10,
    )

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert info.allow_text_output and not info.output_tools
        if not returned(messages):
            return ModelResponse(parts=[ToolCallPart(SAVE, BAD, "bad")])
        return ModelResponse(parts=[TextPart("done")])

    async def echo(**args: object) -> dict:
        return args

    plain = Tool.from_schema(echo, SAVE, "Echo", schema)
    raw = await Agent(FunctionModel(model), tools=[plain]).run("create")
    assert returned(raw.all_messages())[0].content == BAD
    current = Agent(
        FunctionModel(model),
        deps_type=platform.Turn,
        toolsets=[DynamicToolset(platform.available, per_run_step=False, id="catalog")],
        output_type=[str, DeferredToolRequests],
    )
    result = await current.run("create", deps=turn)
    (receipt,) = returned(result.all_messages())
    assert isinstance(receipt.content, dict)
    assert receipt.content["error"] == "INVALID_ARGUMENTS"
    assert receipt.outcome == "success"
    print(
        "Tool.from_schema: extra field passed. OrchMesh:",
        receipt.content,
        receipt.outcome,
    )


async def final_output() -> None:
    calls: list[str] = []

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        (tool,) = info.output_tools
        calls.append(tool.name)
        assert info.allow_text_output and not info.function_tools
        first = messages[0].parts[0]
        assert first.part_kind == "user-prompt"
        if first.content == "chat":
            return ModelResponse(parts=[TextPart("补充资料")])
        args = NEW if len(calls) == 2 else {"name": "报价"}
        return ModelResponse(
            parts=[ToolCallPart(tool.name, args, f"call-{len(calls)}")]
        )

    def accept(draft: Definition) -> str:
        return "received " + draft.name

    for option in (Definition, accept):
        calls.clear()
        runtime = Agent(
            FunctionModel(model), output_type=[str, option, DeferredToolRequests]
        )
        result = await runtime.run("draft")
        assert len(calls) == 2
        if option is Definition:
            assert result.output == Definition.model_validate(NEW)
        else:
            assert result.output == "received 报价"
        print("Final output:", calls, type(result.output).__name__)
        assert (await runtime.run("chat")).output == "补充资料"


async def main() -> None:
    if os.getenv("DBOS__CLOUD") == "true":
        raise RuntimeError("Local test only")
    for package, expected in (
        ("pydantic-ai-slim", "2.83.0"),
        ("pydantic-ai-harness", "0.83.0"),
        ("dbos", "3.9.0"),
    ):
        assert version(package) == expected
        print(package, expected)
    await existing_schema()
    await final_output()
    await durable()


async def durable() -> None:
    # These lists are deliberately outside DBOS. Count actual invocations rather
    # than inferring writes from the messages the model receives on replay.
    writes: list[Definition] = []
    published: list[dict] = []
    requested: list[dict] = []

    async def save(ctx: RunContext[str], change: Change) -> dict:
        if change.id and change.expected_revision != len(writes):
            return {"error": "CONFLICT"}
        previous = writes[-1].model_dump() if change.id else {}
        delta = change.model_dump(
            exclude_unset=True, exclude={"id", "expected_revision"}
        )
        writes.append(Definition.model_validate({**previous, **delta}, extra="forbid"))
        return {"draft_id": "A", "revision": len(writes)}

    async def publish(ctx: RunContext[str], target: Target) -> str:
        assert ctx.tool_call_approved
        args = target.model_dump()
        # Contrast the library default and a server-supplied binding. A real
        # publication must require an authenticated, stored selection every time.
        if ctx.tool_call_metadata and args != ctx.tool_call_metadata["expected"]:
            return "mismatched selection"
        published.append(args)
        return target.trial_task_id

    def precheck(ctx: RunContext[str], target: Target) -> None:
        if target.agent_id != "A":
            raise ModelRetry("Choose agent A for this example.")

    async def request(ctx: RunContext[str], target: Target) -> None:
        requested.append(target.model_dump())
        raise CallDeferred(metadata={"target": target.model_dump()})

    async def available(ctx: RunContext[str]) -> FunctionToolset[str]:
        if ctx.deps == "external":
            return FunctionToolset(
                [Tool(request, name=REQUEST, sequential=True)], id="authorized"
            )
        return FunctionToolset(
            [
                Tool(save, name=SAVE, sequential=True),
                Tool(
                    publish,
                    name=PUBLISH,
                    requires_approval=True,
                    sequential=True,
                    args_validator=None if ctx.deps == "plain" else precheck,
                ),
            ],
            id="authorized",
        )

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert info.allow_text_output and not info.output_tools
        first = messages[0].parts[0]
        assert first.part_kind == "user-prompt"
        case = first.content
        seen = returned(messages)
        names = {t.name for t in info.function_tools}
        if case == "external":
            assert names == {REQUEST, "ask_user_question"}
            if not seen:
                return ModelResponse(parts=[ToolCallPart(REQUEST, TARGET, "req")])
            assert seen[0].content == {"status": "published", "version": "v2"}
            return ModelResponse(parts=[TextPart("done")])
        assert names == {SAVE, PUBLISH, "ask_user_question"}
        if case == "draft" and len(seen) < 5:
            payload = [
                BAD,
                NEW,
                EDIT,
                {**EDIT, "expected_revision": 2, "tools": []},
                EDIT,
            ]
            return ModelResponse(
                parts=[ToolCallPart(SAVE, payload[len(seen)], f"s{len(seen)}")]
            )
        if case == "draft":
            assert seen[1].content == {"draft_id": "A", "revision": 1}
        if case in ("invalid", "unavailable") and not seen:
            proposal = INVALID if case == "invalid" else {**TARGET, "agent_id": "B"}
            return ModelResponse(parts=[ToolCallPart(PUBLISH, proposal, "pub")])
        if case == "mixed" and not seen:
            return ModelResponse(
                parts=[
                    ToolCallPart("ask_user_question", QUESTION, "ask"),
                    ToolCallPart(PUBLISH, TARGET, "pub"),
                ]
            )
        return ModelResponse(parts=[TextPart("done")])

    runtime = Agent(
        FunctionModel(model),
        name="authoring",
        deps_type=str,
        capabilities=[
            DBOSDurability(parallel_execution_mode="sequential"),
            AskUser(answerer=None),
        ],
        toolsets=[DynamicToolset(available, per_run_step=False, id="catalog")],
        output_type=[str, DeferredToolRequests],
    )

    # Same factory and types with no durability capability.
    ordinary = Agent(
        FunctionModel(model),
        deps_type=str,
        capabilities=[AskUser(answerer=None)],
        toolsets=[DynamicToolset(available, per_run_step=False, id="catalog")],
        output_type=[str, DeferredToolRequests],
    )
    local = await ordinary.run("invalid", deps="plain")
    assert local.output == "done" and not local.conversation.deferred_tool_requests
    assert returned(local.all_messages())[0].outcome == "retried"
    print("Without DBOSDurability: invalid typed approval retried.")

    @DBOS.workflow()
    async def run(
        case: str,
        mode: str,
        packed: bytes | None = None,
        results: DeferredToolResults | None = None,
    ) -> bytes:
        result = await runtime.run(
            case if packed is None else None,
            deps=mode,
            conversation=history.unpack(packed) if packed else None,
            deferred_tool_results=results,
        )
        if not result.conversation.deferred_tool_requests:
            assert result.output == "done"
        return history.pack(result.conversation)

    with tempfile.TemporaryDirectory() as directory:
        DBOS(
            config={
                "name": "authoring_probe",
                "system_database_url": f"sqlite:///{Path(directory) / 'dbos.sqlite'}",
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        DBOS.launch()
        try:
            draft = history.unpack(await run("draft", "plain"))
            receipts = returned(draft.messages)
            assert len(receipts) == 5 and receipts[0].outcome == "retried"
            errors = receipts[0].content
            assert isinstance(errors, list) and isinstance(errors[0], dict)
            assert errors[0]["loc"] == ["skills", 0, "admin"]
            for expected, receipt in enumerate(receipts[1:4], 1):
                assert isinstance(receipt.content, dict)
                assert receipt.content["revision"] == expected
            assert receipts[4].content == {"error": "CONFLICT"}
            assert [d.name for d in writes] == ["报价", "报价助手", "报价助手"]
            assert [d.tools for d in writes] == [["web"], ["web"], []]
            assert all(d.instructions == NEW["instructions"] for d in writes)
            print(
                "DBOS draft:",
                [r.outcome for r in receipts],
                [d.tools for d in writes],
                receipts[4].content,
            )
            for mode in ("plain", "checked"):
                with SetWorkflowID(mode):
                    result = history.unpack(await run("invalid", mode))
                steps = await DBOS.list_workflow_steps_async(mode)
                names = [s["function_name"].split(".")[-1] for s in steps]
                print("DBOS approval schema:", mode, names)
                if mode == "plain":
                    assert names == ["get_tools", "request"]
                    assert result.deferred_tool_requests
                    assert (
                        result.deferred_tool_requests.validated_args["pub"] == INVALID
                    )
                    rejected = history.unpack(
                        await run(
                            "invalid",
                            mode,
                            history.pack(result),
                            result.deferred_tool_requests.build_results(
                                approvals={"pub": True}
                            ),
                        )
                    )
                    assert returned(rejected.messages)[0].outcome == "retried"
                else:
                    assert "validate_args" in names and "call_tool" not in names
                    assert not result.deferred_tool_requests
                    assert returned(result.messages)[0].outcome == "retried"
            unavailable = history.unpack(await run("unavailable", "checked"))
            assert not unavailable.deferred_tool_requests
            assert returned(unavailable.messages)[0].outcome == "retried"
            packed = await run("mixed", "checked")
            pending = history.unpack(packed).deferred_tool_requests
            assert not published and pending
            assert (
                pending.kind("ask") == "question" and pending.kind("pub") == "approval"
            )
            assert pending.validated_args["pub"] == TARGET
            with raises(ValueError, match="Unexpected approval request"):
                platform.actions(pending)
            with raises(ValueError, match="not in"):
                pending.build_results(calls={"pub": True})
            with raises(ValueError, match="not in"):
                pending.build_results(approvals={"other": True})

            (action,) = platform.actions(DeferredToolRequests(calls=pending.calls))
            row = PendingAction(call_id=action.call_id, payload=action.payload)
            answer = pauses.validate_answer(
                row, {"answers": [{"id": "报价", "selected": ["含税"]}]}
            )["result"]
            assert pending.remaining(pending.build_results(calls={"ask": answer}))
            print("DBOS mixed:", answer, pending.kind("pub"))

            async def resume(
                approve: bool | ToolApproved, *, bind: bool = False
            ) -> ToolReturnPart:
                results = pending.build_results(
                    calls={"ask": answer},
                    approvals={"pub": approve},
                    metadata={"pub": {"expected": TARGET}} if bind else None,
                    answered_by={"pub": "test-owner"},
                )
                resumed = history.unpack(await run("mixed", "checked", packed, results))
                parts = {p.tool_call_id: p for p in returned(resumed.messages)}
                assert (
                    not resumed.deferred_tool_requests
                    and parts["ask"].content == answer
                )
                assert parts["pub"].answered_by == "test-owner"
                return parts["pub"]

            assert (await resume(False)).outcome == "denied" and not published
            for _ in range(2):
                with SetWorkflowID("same-decision"):
                    assert (await resume(True, bind=True)).content == "T42"
            assert published == [TARGET]
            # A fresh workflow can still consume the same saved conversation.
            assert (await resume(True, bind=True)).content == "T42"
            assert published == [TARGET, TARGET]
            override = ToolApproved(override_args=OTHER)
            assert (await resume(override)).content == "T43"
            assert (await resume(override, bind=True)).content == "mismatched selection"
            assert published == [TARGET, TARGET, OTHER]
            print(
                "DBOS approved tool entries:", [t["trial_task_id"] for t in published]
            )
            # Simulate a publish endpoint returning its committed receipt. The
            # agent has a request tool only, never a tool that can publish.
            external = await run("external", "external")
            waiting = history.unpack(external).deferred_tool_requests
            assert waiting and waiting.kind("req") == "external"
            assert waiting.metadata["req"]["target"] == TARGET
            with raises(ValueError, match="Unexpected deferred tool"):
                platform.actions(waiting)
            receipt = {"status": "published", "version": "v2"}
            done = await run(
                "external",
                "external",
                external,
                waiting.build_results(calls={"req": receipt}),
            )
            assert not history.unpack(done).deferred_tool_requests
            assert requested == [TARGET] and published == [TARGET, TARGET, OTHER]
            print("External receipt: one request, no second tool execution.")
        finally:
            DBOS.destroy()


if __name__ == "__main__":
    with models.override_allow_model_requests(False):
        asyncio.run(main())
