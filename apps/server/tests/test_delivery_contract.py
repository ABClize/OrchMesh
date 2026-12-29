"""A delegate cannot turn a successful model response into the wrong deliverable."""

from contextlib import aclosing
from types import SimpleNamespace

import pytest
from conftest import authenticated
from fastapi import HTTPException
from pydantic_ai import (
    Agent,
    CallDeferred,
    Conversation,
    DeferredToolRequests,
    ModelRetry,
)
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select
from test_child_delivery import KEY, MCP, bind_receipt, settle
from test_task_coordination import series
from toolkit import invoke

from orchmesh.platform import agent, artifacts, history, tools
from orchmesh.platform.coordination import claim, delegate, task_result
from orchmesh.platform.delivery import InvalidDelivery, Selection, mcp_response, report
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.lifecycle import advance, finish
from orchmesh.platform.operations import UNKNOWN_RECEIPT, local_receipt
from orchmesh.platform.result_pages import result_page, structured_document
from orchmesh.platform.turn import Turn, prepare
from orchmesh.storage import Artifact, Task

SAMPLE = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "n": {"type": "integer"},
            "flag": {"type": "boolean"},
        },
    },
}


@pytest.mark.parametrize("mode", ["original", "structured", "report"])
async def test_report_instructions_only_apply_to_delegated_reports(app, mode):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(
            app,
            client,
            count=1,
            delivery=mode,
            result_schema=SAMPLE if mode == "structured" else None,
        )
        async with service.db.sessions.begin() as session:
            for token in (root, child):
                task = await session.get(Task, token.task_id)
                turn = await prepare(session, task, token)
                assert ("分析报告" in turn.instructions) == (
                    token is child and mode == "report"
                )
                assert ("说清楚你实际核实了什么" in turn.instructions) == (
                    token is child and mode == "report"
                )


async def test_report_only_agent_refuses_impossible_delegations_before_enqueue(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, count=1)
        (entry,) = (await invoke(service, root, "discover_agents", {}))["agents"]
        assert entry["deliveries"] == ["report"]
        for mode in ["original", "structured"]:
            with pytest.raises(HTTPException) as exc:
                await delegate(
                    service,
                    root,
                    "different",
                    entry["id"],
                    "查订单",
                    delivery=mode,
                    result_schema=SAMPLE if mode == "structured" else None,
                )
            assert exc.value.status_code == 422
        assert service.client.enqueue_in_transaction.call_count == 2
        async with service.db.sessions.begin() as session:
            item = await session.get(Task, child.task_id)
            turn = await prepare(session, item, child)
            assert not turn.builtin.knowledge
            assert "search_knowledge" not in {
                tool.name for tool in tools.functions("basic", turn.builtin)
            }
            assert (
                turn.delivery == "report" and "deliver_result" not in turn.instructions
            )


@pytest.mark.parametrize(
    "mode,candidate",
    [
        ("original", {"summary": "verbatim text"}),
        ("structured", {"summary": '{"items":[]}'}),
        ("report", {"selection": {"kind": "input", "key": "unknown"}}),
        ("report", {"summary": "  \n "}),
        ("report", {"summary": "report", "delivery": {"id": "forged"}}),
    ],
)
async def test_success_requires_the_frozen_form_even_after_a_join(app, mode, candidate):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(
            app,
            client,
            count=1,
            delivery=mode,
            result_schema=SAMPLE if mode == "structured" else None,
        )
        (entry,) = (await invoke(service, root, "discover_agents", {}))["agents"]
        sub = await delegate(
            service, child, "sub", entry["id"], "再查", delivery="report"
        )
        async with service.db.sessions.begin() as session:
            grandchild = await claim(session, sub["task_id"])
            pid = await finish(session, service, child, "succeeded", candidate)
            assert pid
        async with service.db.sessions.begin() as session:
            await finish(session, service, grandchild, "succeeded", {"summary": "ok"})
        with pytest.raises(InvalidDelivery):
            async with service.db.sessions.begin() as session:
                await advance(session, service, child.task_id, pid)
        async with service.db.sessions() as session:
            assert not (await session.get(Task, child.task_id)).outcome
            assert not await session.scalar(select(Artifact))


@pytest.mark.parametrize(
    "value",
    [
        "null",
        "false",
        "3",
        '"a"',
        {"price": float("nan")},
        '{"x":0,"x":1}',
        '{"x":1e999}',
        '[{"x":1,"x":2}]',
        '{"x":"\\ud800"}',
        "[] invalid",
    ],
)
def test_invalid_structured_values_never_count_as_json_documents(value):
    with pytest.raises(ValueError):
        structured_document(value)


@pytest.mark.parametrize("value", ['{"x":1,"x":2}', "42", "plain text"])
async def test_settlement_rejects_invalid_structured_receipts(app, value):
    async with aclosing(await authenticated(app)) as client:
        service, _, child = await series(
            app, client, 1, delivery="structured", result_schema=SAMPLE
        )
        async with service.db.sessions.begin() as session:
            await bind_receipt(session, child, value)
        with pytest.raises(InvalidDelivery):
            async with service.db.sessions.begin() as session:
                await settle(session, service, child, "mcp", KEY)
        async with service.db.sessions() as session:
            assert not await session.scalar(select(Artifact))
            assert not (await session.get(Task, child.task_id)).outcome


async def test_format_failure_preserves_the_contract_and_review_requirement(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(
            app, client, 1, delivery="structured", result_schema=SAMPLE
        )
        error = "原件不符合委派要求的数据格式。"
        async with service.db.sessions.begin() as session:
            await finish(session, service, child, "failed", {"error": error})
        page = await invoke(
            service, root, "get_task_result", {"task_id": child.task_id}
        )
        assert page["error"] == error and page["result"] is None
        hint = page["unavailable"]
        assert "停止依赖这份数据" in hint and "独立复核" in hint
        assert "仅需文字结论" in hint and "report" in hint and "不得降级" in hint


async def test_only_selected_valid_json_is_published_even_without_extension(
    app, tmp_path
):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(
            app, client, 1, delivery="structured", result_schema=SAMPLE
        )
        (entry,) = (await invoke(service, root, "discover_agents", {}))["agents"]
        assert set(entry["deliveries"]) == {"structured", "original", "report"}
        doc = b'\xef\xbb\xbf[{"n":0,"flag":false,"missing":null}]\r\n'
        raw = await artifacts.store(
            tmp_path, child.task_id, "saved", 0, "raw.data", doc
        )
        fake = await artifacts.store(
            tmp_path, child.task_id, "saved", 1, "fake.json", b"null"
        )
        payload = {"kind": "orchmesh.files.v1", "files": [fake, raw]}
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, child.task_id)
            session.add(local_receipt(task, "saved", "present", {}, payload))
        with pytest.raises(InvalidDelivery):
            async with service.db.sessions.begin() as session:
                await settle(session, service, child, "present", fake["id"])
        async with service.db.sessions.begin() as session:
            await settle(session, service, child, "present", raw["id"])
        full = await task_result(service, root, child.task_id)
        assert full["delivery"] == "structured" and full["result"][0]["flag"] is False
        assert [row["id"] for row in full["artifacts"]] == [raw["id"]]
        field = await task_result(
            service, root, child.task_id, json_path=[0, "missing"]
        )
        assert field["found"] and field["result"] is None
        async with service.db.sessions() as session:
            assert await session.get(Artifact, fake["id"]) is None
            item = await session.get(Artifact, raw["id"])
            assert await artifacts.verified_bytes(tmp_path, item) == doc


def test_large_typed_result_offers_a_path_instead_of_invalid_partial_json():
    text = '{"rows":[{"code":"' + "x" * 2000 + '"}]}'
    source = {"format": "json", "name": "ledger"}
    page = result_page(text, None, None, source=source)
    assert page["preview"] and page["structure"] == {"keys": ["rows"]}
    assert page["result"] is None and "json_path" in page["read"]
    assert result_page(text, 0, 4, source=source)["result"] == text[:4]


@pytest.mark.parametrize("mode", ["structured", "original", "report"])
async def test_pa_reuses_late_mcp_result_after_durable_pause(mode):
    turn = Turn(
        token=SimpleNamespace(task_id="child", root_id="parent"),
        model={"context_window": 8192},
        instructions="rules",
        prompt="check",
        timeout=15,
        request_limit=5,
        delivery=mode,
    )
    app = SimpleNamespace(live={})
    calls = []

    async def mcp__ledger__check():
        calls.append(True)
        raise CallDeferred(metadata={"operation_id": KEY})

    async def respond(messages, info):
        if not calls:
            return ModelResponse([ToolCallPart(MCP, {}, "pending")])
        content = messages[-1].parts[0].content
        if mode == "report":
            assert not info.output_tools and info.allow_text_output
            assert content == {"records": [1]}
            return ModelResponse([TextPart("一条记录")])
        assert not info.allow_text_output
        assert {t.name for t in info.output_tools} == {
            "deliver_result",
            "cannot_deliver",
        }
        assert content["ref"] == KEY[:24]
        return ModelResponse(
            [ToolCallPart("deliver_result", {"ref": content["ref"]}, "send")]
        )

    runtime = Agent(
        FunctionModel(respond),
        deps_type=RunDeps,
        tools=[mcp__ledger__check],
        capabilities=[agent.InspectRequest()],
    )
    waiting = await agent.run(runtime, app, turn, Conversation(), None)
    assert isinstance(waiting.output, DeferredToolRequests)
    resumed = history.unpack(history.pack(waiting.conversation))
    result = await agent.run(runtime, app, turn, resumed, {"pending": {"records": [1]}})
    assert result.output == ("一条记录" if mode == "report" else Selection("mcp", KEY))
    assert len(calls) == 1


def test_unknown_outcome_does_not_offer_a_reference_and_empty_report_retries():
    unknown = {"kind": UNKNOWN_RECEIPT, "unknown": True}
    assert mcp_response("original", KEY, unknown) is unknown
    with pytest.raises(ModelRetry):
        report("  \t")


async def test_model_can_stop_on_an_invalid_receipt_without_repeating_dispatch():
    from orchmesh.platform.delivery import DeliveryFailure

    turn = Turn(
        token=SimpleNamespace(task_id="child", root_id="parent"),
        model={"context_window": 8192},
        instructions="rules",
        prompt="json",
        timeout=15,
        request_limit=4,
        delivery="structured",
    )
    hits = []

    async def mcp__ledger__check():
        hits.append(True)
        return mcp_response(turn.delivery, KEY, "No JSON here")

    steps = iter(
        [
            ToolCallPart(MCP, {}, "call"),
            ToolCallPart("deliver_result", {"ref": KEY[:24]}, "bad"),
            ToolCallPart("cannot_deliver", {"reason": "wrong_format"}, "stop"),
        ]
    )

    async def respond(messages, info):
        step = next(steps)
        if step.tool_name == "cannot_deliver":
            assert "JSON" in str(messages[-1].parts)
        return ModelResponse([step])

    runtime = Agent(
        FunctionModel(respond),
        deps_type=RunDeps,
        tools=[mcp__ledger__check],
        capabilities=[agent.InspectRequest()],
    )
    result = await agent.run(
        runtime, SimpleNamespace(live={}), turn, Conversation(), None
    )
    assert result.output == DeliveryFailure(reason="wrong_format")
    assert hits == [True]


@pytest.mark.parametrize(
    "number", ["1e-999", "9007199254740993.0", "1.0000000000000001"]
)
def test_field_lookup_must_not_silently_change_a_json_number(number):
    source = {"name": "data.json"}
    raw = '{"price":' + number + "}"
    with pytest.raises(ValueError):
        structured_document(raw)
    with pytest.raises(ModelRetry):
        result_page(raw, None, None, json_path=["price"], source=source)
    assert result_page(raw, 0, 100, source=source)["result"] == raw
    assert structured_document('{"price":0.10}')["price"] == 0.1


def test_structured_depth_reserves_room_for_the_pa_history_envelope():
    from pydantic_ai.messages import ModelRequest, ToolReturnPart

    def nested(depth):
        return "[" * depth + "0" + "]" * depth

    source = {"name": "data.json", "format": "json"}
    page = result_page(nested(64), None, None, source=source)
    saved = Conversation(
        messages=[ModelRequest([ToolReturnPart("get_task_result", page, "ok")])]
    )
    restored = history.unpack(history.pack(saved))
    assert restored.messages[0].parts[0].content == page
    for depth in (65, 208, 260):
        with pytest.raises(ValueError):
            structured_document(nested(depth))
