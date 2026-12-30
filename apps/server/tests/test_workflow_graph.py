"""The same graph schema and execution path are used in the editor and chat."""

import pytest
from pydantic import ValidationError

from orchmesh.platform.workflow_catalog import Release
from orchmesh.platform.workflow_graph import GraphNode, WorkflowGraph, compile_graph


def node(key, operation, **config):
    return GraphNode(id=key, name=key, operation=operation, x=0, y=0, **config)


def graph(*nodes):
    return WorkflowGraph(name="计算", description="测试", nodes=list(nodes))


def product():
    return graph(
        node("start", "input", inputs={"cups": "quantity", "capacity": "quantity"}),
        node(
            "count",
            "math",
            operator="*",
            fields={"a": "start.cups", "b": "start.capacity"},
        ),
        node("end", "output", fields={"total": "count.result"}),
    )


def test_author_graph_release_round_trips_and_exposes_only_contract():
    original = compile_graph(product(), "custom", "v1")
    restored = Release.model_validate_json(original.model_dump_json())
    assert restored == original
    assert restored.target == "end"
    public = restored.catalog_entry()
    assert "graph" not in public and "nodes" not in public
    assert set(public["inputs"]["required"]) == {"cups", "capacity"}
    assert set(public["outputs"]) == {"total"}
    schema = restored.input_type
    order = {"cups": 38, "capacity": 9}
    assert schema.model_validate(order).model_dump() == order
    for invalid in (True, 0, "38", 10**9 + 1):
        with pytest.raises(ValidationError):
            schema.model_validate({**order, "cups": invalid})
    with pytest.raises(ValidationError):
        schema.model_validate({**order, "extra": 1})


def branches():
    return graph(
        node("order", "input", inputs={"cups": "quantity", "capacity": "quantity"}),
        node(
            "calc",
            "math",
            operator="%",
            fields={"a": "order.cups", "b": "order.capacity"},
        ),
        node("gate", "condition", fields={"value": "calc.result"}),
        node(
            "yes_part",
            "text",
            when="gate.yes",
            fields={"count": "calc.result"},
            content="剩 {count} 件",
        ),
        node("no_part", "text", when="gate.no", content="全部装满。"),
        node(
            "join", "merge", fields={"yes": "yes_part.advice", "no": "no_part.advice"}
        ),
        node("result", "output", fields={"message": "join.advice"}),
    )


def test_only_until_and_branch_routes_are_frozen_at_compile_time():
    plan = compile_graph(branches(), "test", "v1")
    by_id = {n.id: n for n in plan.nodes}
    assert by_id["yes_part"].when == ("gate", True)
    assert by_id["no_part"].when == ("gate", False)
    assert by_id["join"].needs == ("no_part", "yes_part")
    sub = compile_graph(branches(), "test", "v1", scope="until", target="yes_part")
    assert {n.id for n in sub.nodes} == {"gate", "yes_part", "order", "calc"}
    lone = compile_graph(branches(), "test", "v1", scope="only", target="calc")
    assert len(lone.nodes) == 1 and not lone.nodes[0].needs
    assert lone.input_type.model_validate(dict(a=9, b=7)).model_dump()["b"] == 7


@pytest.mark.parametrize(
    ("key", "update", "error"),
    [
        ("calc", {"fields": {"a": "order.cups"}}, "b"),
        (
            "calc",
            {"fields": {"a": "join.advice", "b": "order.capacity"}},
            "类型",
        ),
        ("gate", {"needs": ["join"]}, "循环"),
        ("gate", {"operator": "**"}, "比较"),
        ("yes_part", {"when": "gate.no"}, "分支"),
        ("no_part", {"when": "gate.yes"}, "分支"),
        ("result", {"fields": {"mistake": "yes_part.advice"}}, "汇合"),
        ("result", {"fields": {"stale": "calc.amount"}}, "失效"),
        ("yes_part", {"content": "{unknown}"}, "unknown"),
        (
            "join",
            {"fields": {"yes": "no_part.advice", "no": "yes_part.advice"}},
            "分支",
        ),
    ],
)
def test_invalid_wires_and_branch_meanings_are_rejected(key, update, error):
    flow = branches()
    flow = flow.model_copy(
        update={
            "nodes": [
                s.model_copy(update=update) if s.id == key else s for s in flow.nodes
            ]
        }
    )
    with pytest.raises(ValueError, match=error):
        compile_graph(flow, "test", "v1")


async def trial(client, flow, values, **scope):
    path = "/api/workflows/drafts"
    created = (
        (await client.post(path, json=flow.model_dump(mode="json")))
        .raise_for_status()
        .json()
    )
    route = f"{path}/{created['id']}/trials"
    payload = {"revision": 1, "request_id": created["id"], "inputs": values, **scope}
    return (await client.post(route, json=payload)).raise_for_status().json()["id"]


@pytest.mark.parametrize(
    ("cups", "expected", "skipped"),
    [(38, "剩 2 件", "no_part"), (36, "全部装满。", "yes_part")],
)
async def test_user_graph_trial_uses_only_mapped_values_and_chosen_branch(
    app, cups, expected, skipped
):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import configure
    from test_workflows import run_step

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        tid = await trial(client, branches(), {"cups": cups, "capacity": 9})
        assert await run_step(service, tid) is None
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert detail["status"] == "succeeded"
        steps = {s["id"]: s for s in detail["workflow_steps"]}
        assert steps[skipped]["status"] == "skipped"
        assert steps["result"]["output"] == {"message": expected}
        assert steps["join"]["inputs"] == {("yes" if cups == 38 else "no"): expected}


async def test_trial_single_merge_and_skipped_target(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import configure
    from test_workflows import run_step

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        tid = await trial(
            client, branches(), {"yes": "已完成"}, scope="only", target="join"
        )
        assert await run_step(service, tid) is None
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        (result,) = detail["workflow_steps"]
        assert result["output"] == {"advice": "已完成"}
        tid = await trial(
            client,
            branches(),
            {"cups": 36, "capacity": 9},
            scope="until",
            target="yes_part",
        )
        assert await run_step(service, tid) is None
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert [s["id"] for s in detail["workflow_steps"]] == [
            "order",
            "calc",
            "gate",
            "yes_part",
        ]
        assert detail["workflow_steps"][-1]["status"] == "skipped"
        assert "跳过" in detail["result"]


def test_integer_arithmetic_failures_and_template_growth_are_bounded():
    from orchmesh.platform.tool_errors import PlatformToolError
    from orchmesh.platform.workflow_runtime import compute

    for op, values, error in (
        ("//", {"a": 9, "b": 0}, "零"),
        ("*", {"a": 10**9, "b": 2}, "范围"),
    ):
        with pytest.raises(PlatformToolError, match=error):
            compute(node("calc", "math", operator=op), values)
    with pytest.raises(PlatformToolError, match="过长"):
        compute(node("word", "text", content="{a}" * 1000), {"a": "字" * 3900})
    assert compute(
        node("word", "text", content="{a}"), {"a": "{b}", "b": "已替换"}
    ) == {"advice": "{b}"}


def shipping_graph(bindings):
    order, calc, gate, _, no_part, merge, _ = branches().nodes
    order.inputs["warehouse"] = "text"
    stock = node(
        "stock",
        "agent",
        binding=bindings["stock"],
        content="核对库存",
        fields={"warehouse": "order.warehouse"},
    )
    packing = node(
        "packaging",
        "agent",
        binding=bindings["packaging"],
        when="gate.yes",
        content="核对数量",
        fields={"cups": "order.cups", "capacity": "order.capacity"},
    )
    merge.fields["yes"] = "packaging.advice"
    result = node(
        "output", "output", fields={"stock": "stock.advice", "advice": "join.advice"}
    )
    return graph(order, calc, stock, gate, packing, no_part, merge, result).model_copy(
        update={"name": "出货复核"}
    )


async def test_authored_agent_branches_do_not_share_inputs(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import series
    from test_workflows import resume_flow, run_step, shipping_setup

    from orchmesh.platform.coordination import claim
    from orchmesh.platform.lifecycle import finish

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        _, bindings = await shipping_setup(service, root, client)
        tid = await trial(
            client,
            shipping_graph(bindings),
            {"warehouse": "东仓", "cups": 38, "capacity": 9},
        )
        pid = await run_step(service, tid)
        steps = {
            s["id"]: s
            for s in (await client.get("/api/tasks/" + tid)).json()["workflow_steps"]
        }
        assert steps["stock"]["inputs"] == {"warehouse": "东仓"}
        assert steps["packaging"]["inputs"] == {"cups": 38, "capacity": 9}
        async with service.db.sessions.begin() as session:
            for k, v in [("stock", "库存不足"), ("packaging", "建议分装")]:
                await finish(
                    session,
                    service,
                    await claim(session, steps[k]["task_id"]),
                    "succeeded",
                    {"summary": v},
                )
        await resume_flow(service, tid, pid)
        detail = (await client.get("/api/tasks/" + tid)).json()
        assert detail["workflow_steps"][-1]["output"] == {
            "stock": "库存不足",
            "advice": "建议分装",
        }


async def test_same_specialist_can_run_twice_with_separate_inputs_and_receipts(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import series
    from test_workflows import resume_flow, run_step, shipping_setup

    from orchmesh.platform.coordination import claim
    from orchmesh.platform.lifecycle import finish
    from orchmesh.storage import Task

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        _, bindings = await shipping_setup(service, root, client)
        items = {"first": "报价", "second": "复核"}
        flow = graph(
            node("start", "input", inputs={"item": "text", "private": "text"}),
            *(
                node(
                    key,
                    "agent",
                    content=prompt,
                    binding=bindings["packaging"],
                    fields={"product": "start.item"},
                )
                for key, prompt in items.items()
            ),
            node("end", "output", fields={key: f"{key}.advice" for key in items}),
        )
        tid = await trial(client, flow, {"item": "杯子", "private": "保密"})
        pid = await run_step(service, tid)
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        steps = {s["id"]: s for s in detail["workflow_steps"]}
        ids = {steps[key]["task_id"] for key in items}
        assert len(ids) == 2
        for key, text in items.items():
            child = steps[key]["task_id"]
            async with service.db.sessions.begin() as session:
                token = await claim(session, child)
                prompt = (await session.get(Task, child)).inputs.request_body["prompt"]
                assert text in prompt and "杯子" in prompt and "保密" not in prompt
                await finish(
                    session, service, token, "succeeded", {"summary": text + "已完成"}
                )
        assert await resume_flow(service, tid, pid) is None
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert detail["workflow_steps"][-1]["output"] == {
            "first": "报价已完成",
            "second": "复核已完成",
        }


async def test_private_delivery_cannot_reach_another_agent_via_template(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import answer_for, question, series
    from test_workflows import resume_flow, run_step, shipping_setup

    from orchmesh.platform.coordination import claim
    from orchmesh.platform.lifecycle import advance, finish
    from orchmesh.platform.pauses import pause

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        _, bindings = await shipping_setup(service, root, client)
        flow = graph(
            node("start", "input", inputs={"item": "text"}),
            node(
                "collect",
                "agent",
                content="确认地区",
                binding=bindings["packaging"],
                fields={"product": "start.item"},
            ),
            node(
                "brief",
                "text",
                content="地区 {place}",
                fields={"place": "collect.advice"},
            ),
            node(
                "send",
                "agent",
                content="报价",
                binding=bindings["packaging"],
                fields={"context": "brief.advice"},
            ),
            node("end", "output", fields={"price": "send.advice"}),
        )
        tid = await trial(client, flow, {"item": "杯子"})
        pid = await run_step(service, tid)
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        child = detail["workflow_steps"][1]["task_id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, child)
            ask = await pause(session, token, [question()])
        (
            await client.post(f"/api/tasks/{child}/answers", json=answer_for(ask))
        ).raise_for_status()
        async with service.db.sessions.begin() as session:
            decision = await advance(session, service, child, ask)
            await finish(
                session, service, decision.token, "succeeded", {"summary": "华东"}
            )
        await resume_flow(service, tid, pid)
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert detail["status"] == "failed"
        send = next(row for row in detail["workflow_steps"] if row["id"] == "send")
        assert send["task_id"] is None and "私有" in send["error"]


@pytest.mark.parametrize(
    "name", ["constructor", "__proto__", "prototype", "toString", "needs", "add"]
)
def test_reserved_names_are_not_accepted_in_port_maps(name):
    with pytest.raises(ValidationError):
        node("message", "input", inputs={name: "text"})


def test_input_boundaries_are_specific_to_the_selected_execution_scope():
    flow = graph(
        node("task", "input", inputs={"customer": "text"}),
        node("example", "text", content="固定"),
    )
    plan = compile_graph(flow, "test", "v1", scope="until", target="example")
    assert plan.input_type.model_validate({}).model_dump() == {}
    plan = compile_graph(flow, "test", "v1", scope="until", target="task")
    with pytest.raises(ValidationError):
        plan.input_type.model_validate({"customer": "name\x00"})
    huge = graph(
        node(
            "task", "input", inputs={"a": "text", "b": "text", "c": "text", "d": "text"}
        )
    )
    plan = compile_graph(huge, "test", "v1", scope="only", target="task")
    with pytest.raises(ValidationError):
        plan.input_type.model_validate(dict.fromkeys("abcd", "x" * 4000))


def test_malformed_template_is_not_silently_shown_as_literal():
    draft = graph(node("template", "text", fields={"a": "input.a"}, content="结果 {a"))
    with pytest.raises(ValueError, match="模板"):
        compile_graph(draft, "test", "v1", scope="only", target="template")


async def test_output_does_not_credit_an_assistant_for_author_text(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import configure
    from test_workflows import run_step

    service = configure(app)
    flow = product()
    flow.get("end").fields["advice"] = "copy.advice"
    flow.nodes.append(node("copy", "text", content="门店自提"))
    async with aclosing(await authenticated(app)) as client:
        tid = await trial(client, flow, {"cups": 38, "capacity": 9})
        await run_step(service, tid)
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert detail["status"] == "succeeded"
        assert "门店自提" in detail["result"]
        assert "包装助手" not in detail["result"]


def test_fixed_tool_inputs_are_typed_and_cannot_be_overridden_at_trial():
    from orchmesh.platform.workflow_graph import WorkflowTool

    tool = WorkflowTool(
        key="a" * 64,
        connection="east",
        name="lookup",
        parameters={"limit": "integer", "open": "boolean", "warehouse": "text"},
        required=["limit", "warehouse"],
    )
    query = node(
        "query",
        "mcp",
        tool=tool,
        fields={"warehouse": "start.name"},
        constants={"limit": 0, "open": False},
    )
    flow = graph(
        node("start", "input", inputs={"name": "text"}),
        query,
        node("end", "output", fields={"data": "query.result"}),
    )
    compile_graph(flow, "flow", "v")
    run = compile_graph(flow, "flow", "v", scope="only", target="query")
    assert run.input_type.model_validate({"warehouse": "东仓"}).model_dump() == {
        "warehouse": "东仓"
    }
    with pytest.raises(ValidationError):
        run.input_type.model_validate({"warehouse": "东仓", "limit": 42})
    for invalid in (
        {"limit": True},
        {"limit": "9"},
        {"limit": 0, "open": 0},
        {"limit": 12, "warehouse": "东仓"},
        {"limit": 12, "other": "unknown"},
    ):
        edited = query.model_copy(update={"constants": invalid})
        with pytest.raises(ValueError, match="固定值"):
            compile_graph(graph(flow.nodes[0], edited, flow.nodes[2]), "flow", "v")


def test_analysis_report_fields_drive_typed_ports_without_extract_steps():
    from orchmesh.platform.tool_errors import PlatformToolError
    from orchmesh.platform.workflow_graph import output_types
    from orchmesh.platform.workflow_runtime import assignment, report_fields

    analysis = node(
        "check",
        "agent",
        content="核对库存",
        fields={"sku": "start.sku"},
        binding={"agent_id": "a", "version_id": "v"},
        report_fields={"report": "text", "gap": "integer"},
    )
    flow = graph(
        node("start", "input", inputs={"sku": "text"}),
        analysis,
        node("gate", "condition", fields={"value": "check.gap"}),
        node(
            "review",
            "human",
            fields={"report": "check.report", "required": "gate.partial"},
        ),
        node("end", "output", fields={"report": "review.advice", "gap": "check.gap"}),
    )
    compile_graph(flow, "w", "v")
    assert output_types(flow, "end") == {"report": "text", "gap": "integer"}
    assert "gap" in assignment(analysis, {"sku": "A"}).prompt
    assert report_fields(analysis, '{"report":"短缺","gap":8}') == {
        "report": "短缺",
        "gap": 8,
    }
    for invalid in (
        "{}",
        '{"report":"短缺","gap":false}',
        '{"report":"短缺","gap":"8"}',
        '{"report":"短缺","gap":1,"gap":2}',
        '{"report":"短缺","gap":1,"extra":0}',
    ):
        with pytest.raises(PlatformToolError):
            report_fields(analysis, invalid)


async def test_author_fields_round_trip_without_implied_operations(app):
    from contextlib import aclosing

    from conftest import authenticated
    from test_task_coordination import configure
    from test_workflows import run_step

    from orchmesh.platform.workflow_subflows import interface

    values = {"boxes": 5, "empty_slots": 7, "last_box_cups": 2, "available_boxes": 4}
    flow = graph(
        node("start", "input", inputs=dict.fromkeys(values, "integer")),
        node("end", "output", fields={k: "start." + k for k in values}),
    )
    release = compile_graph(flow, "custom", "v1")
    assert set(release.catalog_entry()["outputs"]) == values.keys()
    assert interface(release).outputs == dict.fromkeys(values, "integer")
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        for scope in ({}, {"scope": "only", "target": "end"}):
            tid = await trial(client, flow, values, **scope)
            await run_step(service, tid)
            detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
            assert detail["status"] == "succeeded"
            assert detail["workflow_steps"][-1]["output"] == values


def test_branch_text_does_not_decide_whether_a_graph_is_valid():
    flow = branches()
    flow.nodes[2] = flow.get("gate").model_copy(update={"threshold": 7})
    for text in ("全部装满了吗？", "已全部装满了吗？"):
        flow.nodes[4] = flow.get("no_part").model_copy(update={"content": text})
        compile_graph(flow, "custom", "v2")
