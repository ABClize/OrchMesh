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

PRICE = "[OrchMesh 工作流验收] 请调用单价复算工作流，单价 11 元，数量 8 件。"


def price_model(user, seen, body):
    if user.endswith("后台任务回报"):
        assert not body.get("tools")
        assert "total · 88" in user
        return {"content": "总价为 88 元。"}
    assert user.endswith(PRICE)
    if "catalog" not in seen:
        query = "单价复算"
        return call("catalog", "discover_workflows", query=query)
    release = json.loads(seen["catalog"])["workflows"][0]
    if "price" not in seen:
        return call(
            "price",
            "start_background_workflow",
            workflow_id=release["workflow_id"],
            version_id=release["version_id"],
            inputs={"price": 11, "count": 8},
        )
    assert json.loads(seen["price"])["status"] == "accepted"
    return {"content": "已受理，完成后回报。"}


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
    assert report.strip()
    print("PRICE", report)
    assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
    mode = "live" if live else "scripted"
    print(f"PASS {mode} model, authored workflow, trial 27, published 88", flush=True)

    return draft["id"], trial["candidate_id"]


def mixed_report(app, model, workflow_id, version_id):
    ready = threading.Event()

    def respond(user, seen, body):
        if user.endswith("MIXED"):
            if "flow" not in seen:
                return batch(
                    call(
                        "flow",
                        "start_background_workflow",
                        workflow_id=workflow_id,
                        version_id=version_id,
                        inputs={"price": 11, "count": 8},
                    ),
                    call("agent", "start_background_task", task="FREIGHT"),
                )
            assert "agent" in seen and ready.wait(30)
            return {"content": "SENT"}
        if user.endswith("FREIGHT"):
            return {"content": "RATE_7"}
        if user.endswith("后台任务回报"):
            assert "RATE_7" in user and "total · 88" in user
            return {"content": "运费为 7 元。总价 88 元。"}
        assert user.endswith("FOLLOWUP")
        assert "运费为 7 元。" in str(body) and "总价 88 元" in str(body)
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
    assert text.startswith("运费为 7 元。") and text.count("总价 88 元") == 1
    assert app.wait(*app.start("FOLLOWUP", "continue", cid))["result"] == "OK"
    print("PASS one mixed report and both results retained for follow-up")


def shipping_model(user, seen, body):
    if user.endswith("后台任务回报"):
        assert not body.get("tools")
        return {"content": "已停止"}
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
                inputs={"warehouse": "east"},
            )
        if "parallel" not in seen:
            return call("parallel", "start_background_task", task="INDEPENDENT")
        return {"content": "SENT"}
    if user.endswith("INDEPENDENT"):
        return ask("separate")
    if user.endswith("CONTINUE"):
        return {"content": "CHAT"}
    if '"warehouse": "sample"' in user:
        return {"content": "试跑完成"}
    if "查询指定仓库" in user:
        if "stock" not in seen:
            return call("stock", "mcp__journal__shipment_receipt", order="east")
        assert "available_boxes" in seen["stock"]
        return {"content": "可用 6 箱"}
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
            "order 填写仓库名称，报告实际箱数。",
        ),
        ("packaging", "包装助手", "核对仓库后提供包装建议。"),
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


def publish_review(app, bindings, previous=None):
    graph = dict(
        name="出货复核",
        description="查询指定仓库的库存并核对包装",
        nodes=[
            dict(
                id="input", name="仓库", operation="input", inputs={"warehouse": "text"}
            ),
            dict(
                id="stock",
                name="查库存",
                operation="agent",
                binding=bindings["stock"],
                content="查询指定仓库可用箱数。",
                fields={"warehouse": "input.warehouse"},
            ),
            dict(
                id="packaging",
                name="查包装",
                operation="agent",
                binding=bindings["packaging"],
                content="核对仓库并给出尾箱包装建议。",
                fields={"warehouse": "input.warehouse"},
            ),
            dict(
                id="output",
                name="复核结果",
                operation="output",
                fields={"inventory": "stock.advice", "packing": "packaging.advice"},
            ),
        ],
    )
    if previous:
        path = "workflows/drafts/" + previous["id"]
        draft = (
            app.client.put(
                path, json={"graph": graph, "revision": previous["revision"]}
            )
            .raise_for_status()
            .json()
        )
    else:
        draft = app("workflows/drafts", **graph)
        path = "workflows/drafts/" + draft["id"]
    trial = app(
        path + "/trials",
        revision=draft["revision"],
        request_id=draft["candidate_id"],
        inputs={"warehouse": "sample"},
    )
    app.wait(trial["conversation_id"], trial["id"])
    return app(path + "/publish", revision=draft["revision"], proof_id=trial["id"])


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
            dest = configure(app, url, "eager")
            app.client.put(
                f"mcp/{dest}/state", json={"id": dest, "enabled": False}
            ).raise_for_status()
            stock_id = bindings["stock"]["agent_id"]
            path = f"agents/{stock_id}/mcp-access"
            original, _ = consent(app, path)
            release = publish_review(app, bindings)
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
            publish_review(
                app,
                {**bindings, "stock": {"agent_id": stock_id, "version_id": new}},
                release,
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
            assert "尾箱加隔板" in result and "可用 6 箱" in result
            assert app.get(f"tasks/{job}")["version_id"] == release["current_version"]
            report = report_for(app, cid, job)
            # The inventory answer was private. Never send the result to another agent.
            text = app.wait(cid, report)["result"]
            assert text == "出货复核 · 已完成\n\n" + result, text
            assert len([t for t in app.tasks(cid) if t["parent_id"] == job]) == 2
            assert effects == ["east"]
            (stock_task,) = [
                t
                for t in app.tasks(cid)
                if t["agent_id"] == stock_id and t["parent_id"] == job
            ]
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
    args = parser.parse_args()
    options = {}
    if args.live:
        from live_model import route

        profile, options = route()
        print("Live model", profile.id, flush=True)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(price_model) as model,
    ):
        dsn, db = connect(*pg)
        password = secrets.token_hex(24)
        with db, api(Path(folder), model, password, dsn, overrides=options) as app:
            ids = authored_price(app, args.live)
            if not args.live:
                mixed_report(app, model, *ids)
        if not args.live:
            shipping_recovery(Path(folder), dsn, password, model)
        print("PASS workflow dispatch, node records and original chat report")


if __name__ == "__main__":
    main()
