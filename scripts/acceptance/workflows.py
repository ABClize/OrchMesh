"""Workflow acceptance with real PostgreSQL and DBOS. --live opts into model charges."""

import argparse
import asyncio
import json
import secrets
import tempfile
import threading
from pathlib import Path

from agent_publication import reader, register
from background_tasks import report_for
from harness import api, batch, call, model_server
from mcp_recovery import configure, journal, journal_env
from postgres import connect, database, until
from restore import consent
from runtime_recovery import ask, submit

ORDER = "[OrchMesh 工作流验收] 用装箱复核流程检查这笔 38 杯订单，每箱 9 杯。"
PRICE = "[OrchMesh 工作流验收] 请调用单价复算工作流，单价 11 元，数量 8 件。"


def packing_model(user, seen, body):
    authored = user.endswith(PRICE)
    assert authored or user.endswith(ORDER)
    if "catalog" not in seen:
        query = "单价复算" if authored else "装箱复核"
        return call("catalog", "discover_workflows", query=query)
    release = json.loads(seen["catalog"])["workflows"][0]
    if "packing" not in seen:
        return call(
            "packing",
            "start_background_workflow",
            workflow_id=release["workflow_id"],
            version_id=release["version_id"],
            inputs={"price": 11, "count": 8}
            if authored
            else {"cups": 38, "capacity": 9},
        )
    assert json.loads(seen["packing"])["status"] == "accepted"
    return {"content": "已受理，完成后回报。"}


def packing(app):
    cid, tid = app.start(ORDER, "dispatch-packing")
    app.wait(cid, tid, seconds=120)
    tools = [
        p["name"]
        for m in app.get(f"tasks/{tid}")["messages"]
        if m["role"] == "assistant"
        for p in m["content"]
        if p["type"] == "toolCall"
    ]
    print("workflow tools", tools, flush=True)
    assert (
        "discover_workflows" in tools and tools.count("start_background_workflow") == 1
    )
    (job,) = [t for t in app.tasks(cid) if t["background_for"] == tid]
    app.wait(cid, job["id"])
    detail = app.get(f"tasks/{job['id']}")
    assert detail["workflow_id"] == "packing" and detail["version_id"] == "packing-v1"
    assert detail["workflow_steps"][-1]["output"] == {
        "boxes": 5,
        "last_box_cups": 2,
        "empty_slots": 7,
    }
    report = report_for(app, cid, job["id"])
    response = app.wait(cid, report, seconds=120)["result"]
    print("workflow report", response, flush=True)
    assert response == (
        "装箱复核 · 已完成\n\n38 杯，每箱 9 杯，共需 5 箱，尾箱 2 杯，空 7 个位置。"
    )
    assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
    return cid


def authored_price(app, live):
    draft = app(
        "workflows/drafts",
        name="单价复算",
        description="按单价 price（元）与数量 count（件）复算总价 total（元）。",
        nodes=[
            {
                "id": "order",
                "name": "明细",
                "operation": "input",
                "inputs": {"price": "quantity", "count": "quantity"},
            },
            {
                "id": "subtotal",
                "name": "单价乘数量",
                "operation": "math",
                "operator": "*",
                "fields": {"a": "order.price", "b": "order.count"},
            },
            {
                "id": "deliver",
                "name": "交付金额",
                "operation": "output",
                "fields": {"total": "subtotal.result"},
            },
        ],
    )
    path = "workflows/drafts/" + draft["id"]
    request = dict(
        revision=draft["revision"],
        request_id="trial-price",
        inputs={"price": 9, "count": 3},
    )
    trial = app(path + "/trials", **request)
    assert app(path + "/trials", **request)["id"] == trial["id"]
    app.wait(trial["conversation_id"], trial["id"])
    proof = app.get("tasks/" + trial["id"])
    assert proof["workflow_steps"][-1]["output"] == {"total": 27}
    assert not any(
        row["id"] == trial["conversation_id"] for row in app.get("conversations")
    )
    release = app(path + "/publish", revision=draft["revision"], proof_id=trial["id"])
    assert release["current_version"] == trial["candidate_id"]
    (version,) = app.get(path + "/versions")
    assert version["proof_id"] == trial["id"] and version["current"]
    cid, tid = app.start(PRICE, "dispatch-price")
    app.wait(cid, tid, seconds=120)
    calls = [
        p["name"]
        for m in app.get("tasks/" + tid)["messages"]
        if m["role"] == "assistant"
        for p in m["content"]
        if p["type"] == "toolCall"
    ]
    assert (
        "discover_workflows" in calls and calls.count("start_background_workflow") == 1
    )
    (job,) = [t for t in app.tasks(cid) if t["background_for"] == tid]
    app.wait(cid, job["id"])
    detail = app.get("tasks/" + job["id"])
    assert detail["workflow_id"] == draft["id"]
    assert detail["version_id"] == trial["candidate_id"]
    assert detail["workflow_steps"][-1]["output"] == {"total": 88}
    report = app.wait(cid, report_for(app, cid, job["id"]))["result"]
    assert report == "单价复算 · 已完成\n\ntotal · 88", report
    assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
    mode = "live" if live else "scripted"
    print(f"PASS {mode} model, authored workflow, trial 27, published 88", flush=True)


def mixed_report(app, model):
    ready = threading.Event()

    def respond(user, seen, body):
        if user.endswith("MIXED"):
            if "flow" not in seen:
                return batch(
                    call(
                        "flow",
                        "start_background_workflow",
                        workflow_id="packing",
                        version_id="packing-v1",
                        inputs={"cups": 38, "capacity": 9},
                    ),
                    call("agent", "start_background_task", task="FREIGHT"),
                )
            assert "agent" in seen and ready.wait(30)
            return {"content": "SENT"}
        if user.endswith("FREIGHT"):
            return {"content": "RATE_7"}
        if user.endswith("后台任务回报"):
            assert "RATE_7" in user and "尾箱 2 杯" not in user
            return {"content": "运费为 7 元。"}
        assert user.endswith("FOLLOWUP")
        assert "运费为 7 元。" in str(body) and "尾箱 2 杯" in str(body)
        return {"content": "OK"}

    model.scenario = respond
    cid, tid = app.start("MIXED", "dispatch-both")

    def finished():
        jobs = [t for t in app.tasks(cid) if t["background_for"] == tid]
        if len(jobs) == 2 and all(t["status"] == "succeeded" for t in jobs):
            return jobs

    try:
        jobs = until(finished, "two results before foreground reply", seconds=25)
        assert not any(t["reported_by"] for t in jobs)
    finally:
        ready.set()
    app.wait(cid, tid)
    report = report_for(app, cid, jobs[0]["id"])
    assert report == report_for(app, cid, jobs[1]["id"])
    text = app.wait(cid, report)["result"]
    assert text.startswith("运费为 7 元。") and text.count("尾箱 2 杯") == 1
    assert app.wait(*app.start("FOLLOWUP", "continue", cid))["result"] == "OK"
    print("PASS one mixed report and both results retained for follow-up")


def shipping_model(user, seen, body):
    if user.endswith("后台任务回报"):
        return {"content": "已按工作流交付" if "库存充足" in user else "已停止"}
    if user.endswith("TRIAL"):
        return {"content": "READY"}
    if user.endswith("WORKFLOW_ORDER"):
        if "flow" not in seen:
            return call("flow", "discover_workflows", query="出货复核")
        release = json.loads(seen["flow"])["workflows"][0]
        if "ship" not in seen:
            return call(
                "ship",
                "start_background_workflow",
                workflow_id=release["workflow_id"],
                version_id=release["version_id"],
                inputs={"cups": 38, "capacity": 9, "warehouse": "east"},
            )
        if "parallel" not in seen:
            return call("parallel", "start_background_task", task="INDEPENDENT")
        return {"content": "SENT"}
    if user.endswith("INDEPENDENT"):
        return ask("separate")
    if user.endswith("CONTINUE"):
        return {"content": "CHAT"}
    if "查询指定仓库" in user:
        if "stock" not in seen:
            return call("stock", "mcp__journal__shipment_receipt", order="east")
        return call("select", "deliver_result", ref=json.loads(seen["stock"])["ref"])
    if "尾箱包装建议" in user:
        if "box" not in seen:
            return ask("box")
        assert "East" in seen["box"]
        return {"content": "尾箱加隔板"}
    raise AssertionError(user[-90:])


def publish_agents(app, url):
    dest = configure(app, url, "eager")
    app.client.put(
        f"mcp/{dest}/state", json={"id": dest, "enabled": False}
    ).raise_for_status()
    bindings = {}
    for key, name, instructions in (
        (
            "stock",
            "库存助手",
            "使用 shipment_receipt 查询仓库可用箱数，"
            "order 填写仓库名称，交付工具返回的结构化原件。",
        ),
        ("packaging", "包装助手", "根据箱数与空位，提供一句尾箱包装建议。"),
    ):
        draft = app(
            "agents",
            name=name,
            instructions=instructions,
            tools=[],
            mcps=[{"id": dest}] if key == "stock" else [],
        )
        trial = app.start_trial(draft, key="trial-" + key)
        app.wait(*trial)
        published = app.publish(draft["id"], trial[1])
        bindings[key] = {
            "agent_id": draft["id"],
            "version_id": published["published_version"],
        }
    return bindings


def wait_for_shipping(app, cid, job):
    # A real packaging agent can ask for materials. The fixture never approves
    # an operation or acknowledges an unknown result.
    answered = set()

    def completed():
        tasks = app.tasks(cid)
        root = next(t for t in tasks if t["id"] == job)
        if root["status"] in {"succeeded", "failed", "expired", "cancelled"}:
            return True
        for task in tasks:
            if task["parent_id"] != job:
                continue
            for card in task["actions"]:
                assert task["name"] == "包装助手" and card["kind"] == "question"
                key = (card["pause_id"], card["call_id"])
                if key in answered:
                    continue
                assert len(answered) < 3
                facts = "玻璃杯，可用纸板隔板和气泡膜。请按已有信息给出通用建议。"
                answers = [{"id": q["id"], "custom": facts} for q in card["questions"]]
                app.client.post(
                    f"tasks/{task['id']}/answers",
                    json={
                        "pause_id": card["pause_id"],
                        "call_id": card["call_id"],
                        "answer": {"kind": "question", "answers": answers},
                    },
                ).raise_for_status()
                answered.add(key)
                print("Answered packaging fixture question", flush=True)

    until(completed, "live shipping", seconds=120)
    app.wait(cid, job)


def exported_shipping(app, graph, bindings, effects):
    """Run an exported shipping template, with only fixture dependencies."""
    graph["name"] = "东仓装运核单"
    for node in graph["nodes"]:
        if node["operation"] in bindings:
            node["binding"] = bindings[node["operation"]]
    draft = app("workflows/drafts", **graph)
    path = f"workflows/drafts/{draft['id']}"
    trial = app(
        path + "/trials",
        revision=draft["revision"],
        request_id="shipping-trial",
        inputs={"cups": 38, "capacity": 9, "warehouse": "东仓"},
    )
    wait_for_shipping(app, trial["conversation_id"], trial["id"])
    detail = app.get(f"tasks/{trial['id']}")
    steps = {s["id"]: s for s in detail["workflow_steps"]}
    assert steps["packaging"]["status"] == "succeeded"
    assert steps["full"]["status"] == "skipped"
    assert steps["output"]["output"] == {
        "boxes": 5,
        "last_box_cups": 2,
        "empty_slots": 7,
        "available_boxes": 6,
        "sufficient": True,
        "advice": steps["packaging"]["output"]["advice"],
    }
    assert effects == ["东仓"]
    print("PASS exported graph, 38 cups, stock and packaging", flush=True)
    live = app(path + "/publish", revision=draft["revision"], proof_id=trial["id"])
    cid, tid = app.start(
        "[OrchMesh 编排验收] 请实际调用我发布的“东仓装运核单”工作流，"
        "检查东仓 36 杯订单，每箱 9 杯。",
        "studio-live",
    )
    app.wait(cid, tid, seconds=120)
    (flow,) = [t for t in app.tasks(cid) if t["background_for"] == tid]
    job = flow["id"]
    wait_for_shipping(app, cid, job)
    detail = app.get(f"tasks/{job}")
    assert detail["workflow_id"] == draft["id"]
    assert detail["version_id"] == live["current_version"] == trial["candidate_id"]
    steps = {s["id"]: s for s in detail["workflow_steps"]}
    assert steps["packaging"]["status"] == "skipped"
    assert steps["full"]["status"] == "succeeded"
    assert steps["output"]["output"] == {
        "boxes": 4,
        "last_box_cups": 9,
        "empty_slots": 0,
        "available_boxes": 6,
        "sufficient": True,
        "advice": "全部装满。",
    }
    assert effects == ["东仓", "东仓"]
    report = app.wait(cid, report_for(app, cid, job))["result"]
    assert report == graph["name"] + " · 已完成\n\n" + detail["result"]
    assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
    print("PASS published graph, 36 cups, skipped packaging, one report")


def shipping_live(root, dsn, password, model, options, graph=None):
    # Publish the fixture with scripted trials. Switch to live models before
    # the user order, including both delegated calls. No business MCP.
    model.scenario = shipping_model
    with journal(
        count=0, manifest=lambda *_: {"available_boxes": 6}, structured=True
    ) as (url, effects, _, _):
        env = journal_env(url)
        with api(root, model, password, dsn, overrides=env) as app:
            bindings = publish_agents(app, url)
            if graph is None:
                release = app("workflows/shipping", **bindings)
        with api(root, model, password, dsn, overrides={**options, **env}) as app:
            if graph is not None:
                return exported_shipping(app, graph, bindings, effects)
            cid, tid = app.start(
                "[OrchMesh 工作流验收] 用出货复核工作流"
                "检查东仓这笔 38 杯订单，每箱 9 杯。",
                "shipping-live",
            )
            app.wait(cid, tid, seconds=120)
            (flow,) = [t for t in app.tasks(cid) if t["background_for"] == tid]
            job = flow["id"]
            wait_for_shipping(app, cid, job)
            detail = app.get(f"tasks/{job}")
            assert (
                detail["workflow_id"] == "shipping"
                and detail["version_id"] == release["version_id"]
            )
            steps = {s["id"]: s for s in detail["workflow_steps"]}
            assert steps["full"]["status"] == "skipped"
            assert steps["stock"]["task_id"] != steps["packaging"]["task_id"]
            result = steps["output"]["output"]
            assert result["advice"].strip()
            assert result == {
                "boxes": 5,
                "last_box_cups": 2,
                "empty_slots": 7,
                "available_boxes": 6,
                "sufficient": True,
                "advice": result["advice"],
            }
            report = app.wait(cid, report_for(app, cid, job))["result"]
            print("shipping report", report, flush=True)
            assert report == "出货复核 · 已完成\n\n" + detail["result"]
            assert effects == ["东仓"]
            assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
            print("PASS live shipping, two published agents and one local MCP call")


def shipping_recovery(root, dsn, password, model):
    model.scenario = shipping_model

    def stock(order, attempt):
        assert order == "east" and attempt == 1
        return {"available_boxes": 6}

    with journal(count=0, manifest=stock, structured=True) as (url, effects, _, _):
        options = journal_env(url)
        caller_password = secrets.token_hex(24)
        asyncio.run(register(dsn, caller_password))
        with (
            api(root, model, password, dsn, overrides=options) as author,
            reader(author, caller_password) as app,
        ):
            bindings = publish_agents(author, url)
            release = app("workflows/shipping", **bindings)
            assert not app.get("workflows")[-1]["available"]
            dest = configure(app, url, "eager")
            app.client.put(
                f"mcp/{dest}/state", json={"id": dest, "enabled": False}
            ).raise_for_status()
            stock_id = bindings["stock"]["agent_id"]
            path = f"agents/{stock_id}/mcp-access"
            original, _ = consent(app, path)
            assert app.get("workflows")[-1]["available"]
            cid, tid = app.start("WORKFLOW_ORDER", "shipping")
            app.wait(cid, tid)
            flow, other = sorted(
                [t for t in app.tasks(cid) if t["background_for"] == tid],
                key=lambda t: not app.get("tasks/" + t["id"]).get("workflow_id"),
            )
            job = flow["id"]
            app.wait(cid, job, "waiting")

            def ready():
                detail = app.get(f"tasks/{job}")
                steps = {s["id"]: s for s in detail["workflow_steps"]}
                if steps.get("stock", {}).get("status") == "succeeded":
                    return steps["packaging"]["task_id"]

            child = until(ready, "stock committed while packaging waits")
            question = app.wait(cid, child, "waiting")["actions"][0]
            assert app.wait(*app.start("CONTINUE", "another", cid))["result"] == "CHAT"
            app.wait(cid, other["id"], "waiting")
            app(f"conversations/{cid}/stop", task_id=other["id"])
            app.wait(cid, other["id"], "cancelled")
            app.wait(cid, report_for(app, cid, other["id"]))
            assert effects == ["east"]
            # Author publishes a new candidate while this order is paused.
            trial = author.start_trial(author.get(f"agents/{stock_id}"), key="upgrade")
            author.wait(*trial)
            new = author.publish(stock_id, trial[1])["published_version"]
            assert new != bindings["stock"]["version_id"]
            latest, _ = consent(app, path)
            assert latest != original
            app(
                "workflows/shipping",
                stock={"agent_id": stock_id, "version_id": new},
                packaging=bindings["packaging"],
                expected_version_id=release["version_id"],
            )
        with (
            api(root, model, password, dsn, overrides=options) as author,
            reader(author, caller_password) as app,
        ):
            (prior,) = app.get("workflows")[-1]["previous_access"]
            assert prior["grant_id"] == original
            assert app.wait(cid, child, "waiting")["actions"] == [question]
            assert submit(app, child, question, "East") == 200
            result = app.wait(cid, job)["result"]
            assert "尾箱加隔板" in result and "库存充足" in result
            assert app.get(f"tasks/{job}")["version_id"] == release["version_id"]
            report = report_for(app, cid, job)
            assert app.wait(cid, report)["result"] == "出货复核 · 已完成\n\n" + result
            assert len([t for t in app.tasks(cid) if t["parent_id"] == job]) == 2
            assert effects == ["east"]
            (stock_task,) = [t for t in app.tasks(cid) if t["agent_id"] == stock_id]
            assert stock_task["version_id"] == bindings["stock"]["version_id"]
            app.client.delete(path, params={"grant_id": original}).raise_for_status()
            assert app.get(path)["grant_id"] == latest
            assert not app.get("workflows")[-1]["previous_access"]
            print("PASS two users, pinned versions, rebind, old grant revocation")
            print(
                "PASS parallel agents, MCP once, independent stop, restart and answer"
            )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument(
        "--shipping-graph",
        type=Path,
        help="Run only the exported shipping template with --live",
    )
    args = parser.parse_args()
    graph = None
    if args.shipping_graph:
        if not args.live:
            parser.error("--shipping-graph requires --live")
        graph = json.loads(args.shipping_graph.read_text(encoding="utf-8"))
        if not isinstance(graph, dict) or not graph.get("nodes"):
            parser.error("Expected an exported OrchMesh shipping template")
    options = {}
    if args.live:
        from live_model import route

        profile, options = route()
        print("Live model", profile.id, flush=True)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(packing_model) as model,
    ):
        dsn, db = connect(*pg)
        password = secrets.token_hex(24)
        if graph is not None:
            with db:
                return shipping_live(Path(folder), dsn, password, model, options, graph)
        with db, api(Path(folder), model, password, dsn, overrides=options) as app:
            packing(app)
            authored_price(app, args.live)
            if not args.live:
                mixed_report(app, model)
        if args.live:
            shipping_live(Path(folder), dsn, password, model, options)
        else:
            shipping_recovery(Path(folder), dsn, password, model)
        print("PASS workflow dispatch, node records and original chat report")


if __name__ == "__main__":
    main()
