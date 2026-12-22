"""Only data meeting the frozen declaration may reach a calculation."""

import json
from contextlib import aclosing
from copy import deepcopy

import pytest
from conftest import authenticated
from fastapi import HTTPException
from sqlalchemy import select
from test_child_delivery import KEY, bind_receipt, settle
from test_task_coordination import series
from toolkit import invoke

from orchmesh.platform.coordination import delegate, task_result, task_statuses
from orchmesh.platform.delivery import InvalidDelivery
from orchmesh.platform.operations import identity
from orchmesh.platform.result_schema import (
    InvalidSchema,
    ResultMismatch,
    compile_schema,
    freeze_schema,
    validate_result,
)
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.turn import prepare
from orchmesh.storage import Delegation, Operation, Task


def array(item: dict, **rules) -> dict:
    return {"type": "array", "items": item, **rules}


ROW = {
    "type": "object",
    "properties": {
        "sku": {"type": "string", "pattern": r"^[A-Z]{2}$"},
        "quantity": {"type": "integer", "exclusiveMinimum": 0, "maximum": 10},
        "unit_cents": {"type": "integer", "minimum": 0, "multipleOf": 5},
        "confirmed": {"type": "boolean", "const": True},
        "currency": {"type": "string", "enum": ["CNY", "USD"]},
    },
}
SCHEMA = array(ROW, uniqueBy="sku", maxItems=2)
LINE = dict(sku="AB", quantity=10, unit_cents=25, confirmed=True, currency="CNY")


def test_only_validated_fields_are_required_but_original_remains_intact():
    rows = [{**LINE, "detail": None}, {**LINE, "sku": "XY", "unit_cents": 0}]
    before = json.dumps(rows)
    validate_result(SCHEMA, rows)
    assert json.dumps(rows) == before
    assert sum(r["quantity"] * r["unit_cents"] for r in rows) == 250
    for invalid in ([], [LINE, LINE], rows + [LINE], [{}], [None], [LINE, {}]):
        with pytest.raises(ResultMismatch):
            validate_result(SCHEMA, invalid)
    validate_result({**SCHEMA, "minItems": 0}, [])
    with pytest.raises(ResultMismatch, match="duplicate_key"):
        validate_result(SCHEMA, [LINE, {**LINE, "quantity": 4}])
    with pytest.raises(ResultMismatch, match="extra_forbidden") as error:
        validate_result(
            array({**ROW, "additionalProperties": False}),
            [{**LINE, "privateField": "privateValue"}],
        )
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("sku", "ab"),
        ("quantity", 0),
        ("quantity", 11),
        ("quantity", 1.0),
        ("quantity", "1"),
        ("quantity", True),
        ("quantity", None),
        ("unit_cents", -5),
        ("unit_cents", 4),
        ("confirmed", 1),
        ("confirmed", False),
        ("currency", "privateValue"),
    ],
)
def test_no_coercion_or_partial_success(field, wrong):
    with pytest.raises(ResultMismatch) as error:
        validate_result(SCHEMA, [LINE, {**LINE, "sku": "CD", field: wrong}])
    assert f"$[1].{field}" in str(error.value)
    assert "privateValue" not in str(error.value)


def test_decimal_step_is_exact_and_independent_of_context_precision():
    amount = array(
        {"type": "number", "multipleOf": 0.01, "minimum": 0, "exclusiveMaximum": 1}
    )
    validate_result(amount, [0, 0.29, 0.3])
    for bad in (0.291, 0.30000000000000004, -0.01, 1, True, "0.29", float("inf")):
        with pytest.raises(ResultMismatch):
            validate_result(amount, [bad])
    validate_result(array({"type": "number", "multipleOf": 0.01}), [10**30])
    step = 10**50
    big = array({"type": "number", "multipleOf": step})
    validate_result(big, [step])
    for delta in (-1, 1):
        with pytest.raises(ResultMismatch, match="multiple_of"):
            validate_result(big, [step + delta])
    validate_result(array({"type": "number", "enum": [0.29, 1]}), [0.29, 1.0])


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"type": "string"},
        {"type": "object", "properties": {}},
        {**ROW, "required": ["sku"]},
        {**ROW, "additionalProperties": "false"},
        {**ROW, "$ref": "https://example.invalid/schema"},
        {**ROW, "properties": {"sku": {"type": "string", "minLenght": 1}}},
        array({"type": "integer", "minimum": True}),
        array({"type": "integer", "minimum": 1.0}),
        array({"type": "integer", "minimum": 3, "exclusiveMaximum": 3}),
        array({"type": "number", "multipleOf": 0}),
        array({"type": "number", "maximum": float("nan")}),
        array({"type": "string", "pattern": "(?=unsupported)"}),
        array({"type": "string", "maxLength": 1, "minLength": 2}),
        array({"type": "boolean", "enum": [False, 1]}),
        array({"type": "integer", "const": 1, "enum": [1]}),
        array({"type": "string", "enum": ["a", "a"]}),
        array({"type": "string", "const": "x" * 8193}),
        array({"type": "integer"}, uniqueBy="x"),
        array(ROW, uniqueBy="confirmed"),
        array(ROW, uniqueBy="notDeclared"),
        array(ROW, minItems=2, maxItems=1),
    ],
)
def test_invalid_or_silently_ignored_rules_are_rejected(bad):
    with pytest.raises(InvalidSchema):
        compile_schema(bad)


def test_rule_depth_and_stable_numbers_at_the_jsonb_boundary():
    rule = {"type": "string"}
    for _ in range(7):
        rule = array(rule)
    compile_schema(rule)
    with pytest.raises(InvalidSchema):
        compile_schema(array(rule))
    raw = array({"type": "number", "minimum": -0.0, "maximum": 1e20})
    frozen = freeze_schema(raw)
    expected = array({"type": "number", "minimum": 0, "maximum": 10**20})
    assert identity(frozen) == identity(expected) == identity(freeze_schema(frozen))


@pytest.fixture
async def family(app):
    async with aclosing(await authenticated(app)) as client:
        return await series(
            app,
            client,
            1,
            delivery="structured",
            result_schema=SCHEMA,
            share_as="价格清单",
        )


async def test_delegation_schema_is_mandatory_immutable_and_scoped(family):
    service, root, child = family
    (entry,) = (await invoke(service, root, "discover_agents", {}))["agents"]
    args = {"agent_id": entry["id"], "task": "查价格 0", "share_as": "价格清单"}
    for mode, rule in (
        ("report", SCHEMA),
        ("original", SCHEMA),
        ("structured", None),
        ("structured", {"type": "array"}),
    ):
        with pytest.raises(PlatformToolError) as failure:
            await invoke(
                service,
                root,
                "start_agent_task",
                {
                    **args,
                    "delivery": mode,
                    "result_schema": rule,
                },
            )
        assert failure.value.code == "INVALID_RESULT_SCHEMA"
    rule = deepcopy(SCHEMA)
    again = await invoke(
        service,
        root,
        "start_agent_task",
        {
            **args,
            "delivery": "structured",
            "result_schema": rule,
        },
    )
    assert again["reused"] and again["task_id"] == child.task_id
    rule["items"]["properties"]["quantity"]["maximum"] = 20
    with pytest.raises(HTTPException) as error:
        await delegate(
            service, root, "call-0", **args, delivery="structured", result_schema=rule
        )
    assert error.value.status_code == 409
    assert service.client.enqueue_in_transaction.call_count == 2
    distinct = await delegate(
        service, root, "fresh", **args, delivery="structured", result_schema=rule
    )
    assert not distinct["reused"] and distinct["task_id"] != child.task_id
    assert service.client.enqueue_in_transaction.call_count == 3
    async with service.db.sessions.begin() as session:
        task = await session.get(Task, child.task_id)
        turn = await prepare(session, task, child)
        assert json.loads(turn.material)["result_schema"] == SCHEMA
        assert "unit_cents" not in turn.instructions
    assert "unit_cents" not in str(await task_statuses(service, root))


async def test_changed_receipt_or_schema_digest_never_grants_access(family):
    service, root, child = family
    async with service.db.sessions.begin() as session:
        await bind_receipt(session, child, [LINE])
    async with service.db.sessions.begin() as session:
        op = await session.get(Operation, (child.task_id, KEY))
        assert op and op.receipt
        op.receipt = {**op.receipt, "result": [{**LINE, "quantity": 3}]}
    with pytest.raises(InvalidDelivery):
        async with service.db.sessions.begin() as session:
            await settle(session, service, child, "mcp", KEY)
    async with service.db.sessions.begin() as session:
        op = await session.get(Operation, (child.task_id, KEY))
        assert op and op.receipt
        op.receipt = {**op.receipt, "result": [LINE]}
    async with service.db.sessions.begin() as session:
        await settle(session, service, child, "mcp", KEY)
    async with service.db.sessions.begin() as session:
        task = await session.get(Task, child.task_id)
        assert task and task.resolution
        item = task.resolution["delivery"]
        assert item["schema_digest"] == identity(SCHEMA)
        task.resolution = {"delivery": {**item, "schema_digest": "wrong"}}
    with pytest.raises(HTTPException) as failure:
        await task_result(service, root, child.task_id, json_path=[0, "sku"])
    assert failure.value.status_code == 404
    async with service.db.sessions() as session:
        assert not await session.scalar(select(Delegation.collected_at))
