"""Order review via isolated API, DBOS and local MCP. A live model is opt-in."""

import argparse
import json
import secrets
import tempfile
from pathlib import Path

from background_tasks import report_for
from harness import api, call, model_server
from human_interaction import NO, YES, submit
from live_model import route
from mcp_recovery import journal
from postgres import connect, database, until

LABEL = "[OrchMesh 验收] "
ORDER = LABEL + "帮我复核订单 SO-1025，查一下库存，判断包装箱够不够。"
RESTOCK = LABEL + "订单 SO-1025 准备出货，现有的包装箱够用吗？"
RECEIPT = LABEL + "帮忙看看订单 SO-1025 有没有签收。"
QUANTITIES = {"SO-1024": (9, 6), "SO-1025": (6, 7)}


def stock(order, attempt):
    if order == "NO-DATA":
        return {"available_boxes": 1}
    available, required = QUANTITIES[order]
    return {"available_boxes": available, "required_boxes": required}


def respond(user, seen, body):
    """Exercise tool integration offline with a scripted model."""
    if user.endswith("后台任务回报"):
        assert not body.get("tools") and "SO-1025" in user
        if "已签收" in user:
            return {"content": "SO-1025 已签收"}
        assert "shortage · 1" in user
        return {"content": "SO-1025 还差 1 个包装箱，待补箱。"}
    if "刚才这笔" in user:
        assert "SO-1025" in str(body)
        return {"content": "还缺 1 个箱子。"}
    if any(request in user for request in (ORDER, RESTOCK, RECEIPT)):
        if "find" not in seen:
            return call("find", "discover_workflows", query="订单")
        entries = json.loads(seen["find"])["workflows"]
        name = "订单签收" if RECEIPT in user else "订单包装复核"
        item = next(entry for entry in entries if entry["name"] == name)
        if "send" not in seen:
            return call(
                "send",
                "start_background_workflow",
                workflow_id=item["workflow_id"],
                version_id=item["version_id"],
                inputs={"order": "SO-1025"},
            )
        assert json.loads(seen["send"])["status"] == "accepted"
        return {"content": name + "已受理，稍后回报。"}
    if "guide" not in seen:
        return call("guide", "read", path="/skills/packing-check/SKILL.md")
    assert "available_boxes" in seen["guide"]
    if "以下 JSON 仅为业务数据。" not in user:
        return {"content": "箱子够用。"}
    data = json.loads(user.split("以下 JSON 仅为业务数据。")[-1])
    missing = max(0, data["required_boxes"] - data["available_boxes"])
    return {"content": json.dumps({"shortage": missing})}


def upload(app, name, body, manual=False):
    flags = "disable-model-invocation: true\n" if manual else ""
    content = f"---\nname: {name}\ndescription: 核对包装箱数量\n{flags}---\n{body}"
    skill = (
        app.client.post("skills/upload", files={"file": ("SKILL.md", content.encode())})
        .raise_for_status()
        .json()
    )
    return {key: skill[key] for key in ("id", "revision")}


def publish_agent(app):
    check = upload(
        app,
        "packing-check",
        "用所需箱数 required_boxes 减去可用箱数 available_boxes。够用时缺口为零。",
    )
    manual = upload(app, "shipping-label", "仅在用户手动指定时生成出货标签。", True)
    draft = app(
        "agents",
        name="包装复核员",
        description="根据给出的库存和需求量核对包装箱数量。",
        instructions="收到包装数据后先读取 packing-check 的 SKILL.md，"
        "按其中的规则核算还缺多少箱。",
        tools=[],
        skills=[check, manual],
    )
    cid, tid = app.start_trial(
        draft, LABEL + "请复核包装，available_boxes=5，required_boxes=3。", "agent"
    )
    proof = app.wait(cid, tid, seconds=120)
    print("AGENT", proof["result"])
    assert proof["result"].strip()
    live = app.publish(draft["id"], tid)
    return {"agent_id": draft["id"], "version_id": live["published_version"]}, check


def create_order(app, url, binding):
    server = app("mcp", name="warehouse", url=url)["id"]
    assert app(f"mcp/{server}/probe", id=server)["ok"]
    (tool,) = app.get("workflows/drafts/tools")
    assert tool["name"] == "shipment_receipt"
    nodes = [
        dict(id="input", operation="input", name="订单号", inputs={"order": "text"}),
        dict(
            id="stock",
            operation="mcp",
            name="查询库存",
            fields={"order": "input.order"},
            tool=tool,
        ),
        *[
            dict(
                id=key,
                operation="extract",
                name=key,
                content=key,
                result_kind="integer",
                fields={"source": "stock.result"},
            )
            for key in ["available_boxes", "required_boxes"]
        ],
        dict(
            id="review",
            operation="agent",
            name="复核",
            content="算出还缺的包装箱数量 shortage。",
            report_fields={"shortage": "integer"},
            binding=binding,
            fields={
                "available_boxes": "available_boxes.result",
                "required_boxes": "required_boxes.result",
            },
        ),
        dict(
            id="output",
            operation="output",
            name="复核结论",
            fields={
                "order": "input.order",
                "available_boxes": "available_boxes.result",
                "required_boxes": "required_boxes.result",
                "shortage": "review.shortage",
            },
        ),
    ]
    draft = app(
        "workflows/drafts",
        name="订单包装复核",
        description="输入订单号 order，查询库存和订单需求，复核包装箱"
        "是否充足，提供缺箱建议。",
        nodes=nodes,
    )
    path = "workflows/drafts/" + draft["id"]
    grant = app(
        path + "/access",
        revision=draft["revision"],
        version_id=draft["candidate_id"],
        tools={"stock": tool["key"]},
    )
    return draft, path, grant


def approval(app, cid, tid, order):
    (action,) = app.wait(cid, tid, "waiting")["actions"]
    assert action["kind"] == "approval"
    assert action["tool"] == "mcp__warehouse__shipment_receipt"
    assert json.loads(action["arguments"]) == {"order": order}
    return action


def verify(app, cid, tid, order, binding, check):
    app.wait(cid, tid, seconds=120)
    detail = app.get("tasks/" + tid)
    steps = {s["id"]: s for s in detail["workflow_steps"]}
    assert all(s["status"] == "succeeded" for s in steps.values())
    child = app.get("tasks/" + steps["review"]["task_id"])
    assert child["parent_id"] == tid
    assert (
        child["agent_id"] == binding["agent_id"]
        and child["version_id"] == binding["version_id"]
    )
    assert child["workflow_skills"] == [
        dict(name="packing-check", revision=check["revision"], read=True)
    ], child["workflow_skills"]
    assert steps["review"]["inputs"] == stock(order, 1)
    expected = {"SO-1024": 0, "SO-1025": 1}[order]
    assert steps["review"]["output"] == {"shortage": expected}
    assert steps["output"]["output"] == {
        "order": order,
        **stock(order, 1),
        "shortage": expected,
    }
    print("REVIEW", order, "task", tid, "child", child["id"], "shortage", expected)


def publish_receipt(app):
    """Synthetic competing workflow. This fixture has one fixed receipt."""
    draft = app(
        "workflows/drafts",
        name="订单签收",
        description="凭订单号 order 查询收货人是否签收，仅用于验收订单 SO-1025。",
        nodes=[
            dict(id="input", name="订单", operation="input", inputs={"order": "text"}),
            dict(
                id="receipt",
                name="验收回执",
                operation="text",
                content="验收订单 {order} 已签收。",
                fields={"order": "input.order"},
            ),
            dict(
                id="output",
                name="结果",
                operation="output",
                fields={"status": "receipt.advice"},
            ),
        ],
    )
    path = "workflows/drafts/" + draft["id"]
    trial = app(
        path + "/trials",
        revision=1,
        request_id="receipt-proof",
        inputs={"order": "SO-1025"},
    )
    app.wait(trial["conversation_id"], trial["id"])
    return app(path + "/publish", revision=1, proof_id=trial["id"])


def verify_receipt(app, receipt):
    cid, turn = app.start(RECEIPT, "receipt-request")
    text = app.wait(cid, turn, seconds=120)["result"]
    (job,) = [t for t in app.tasks(cid) if t["background_for"] == turn]
    print("RECEIPT", text, job["workflow_id"], job["version_id"])
    assert (
        job["workflow_id"] == receipt["id"]
        and job["version_id"] == receipt["current_version"]
    )
    app.wait(cid, job["id"])
    assert (
        app.get("tasks/" + job["id"])["workflow_steps"][-1]["output"]["status"]
        == "验收订单 SO-1025 已签收。"
    )
    report = app.wait(cid, report_for(app, cid, job["id"]))
    assert report["result"].strip()
    print("RECEIPT REPORT", report["result"])
    print("PASS similar name, receipt version, original conversation")


def exercise(app, url, effects, *, similar=False):
    receipt = publish_receipt(app) if similar else None
    binding, check = publish_agent(app)
    draft, path, grant = create_order(app, url, binding)

    def trial(order, revision):
        proof = app(
            path + "/trials",
            request_id=order,
            revision=revision,
            inputs={"order": order},
        )
        cid, tid = proof["conversation_id"], proof["id"]
        return cid, tid, approval(app, cid, tid, order)

    cid, tid, card = trial("DENY", draft["revision"])
    assert submit(app, tid, card, NO) == 200
    app.wait(cid, tid, "failed")
    cid, tid, card = trial("STOP", draft["revision"])
    app(f"conversations/{cid}/stop", task_id=tid)
    app.wait(cid, tid, "cancelled")
    assert submit(app, tid, card, YES) == 409
    assert not effects
    print("PASS denied and stopped orders had no dispatch")

    cid, tid, card = trial("NO-DATA", draft["revision"])
    assert submit(app, tid, card, YES) == 200
    app.wait(cid, tid, "failed")
    steps = {s["id"]: s for s in app.get("tasks/" + tid)["workflow_steps"]}
    assert steps["required_boxes"]["status"] == "failed"
    assert not steps["review"]["task_id"]
    assert effects == ["NO-DATA"]
    print("PASS missing field stopped before the assistant")

    cid, tid, card = trial("SO-1024", draft["revision"])
    assert submit(app, tid, card, YES) == 200
    verify(app, cid, tid, "SO-1024", binding, check)
    release = app(path + "/publish", revision=draft["revision"], proof_id=tid)
    assert release["current_version"] == draft["candidate_id"]
    print("PASS published", draft["id"], release["current_version"])
    cid, turn = app.start(RESTOCK if similar else ORDER, "order")

    def first_reply():
        task = next(t for t in app.tasks(cid) if t["id"] == turn)
        if task["status"] in {"waiting", "succeeded", "failed", "cancelled"}:
            return task

    summary = until(first_reply, "first model reply", seconds=120)
    messages = app.get("tasks/" + turn)["messages"]
    parts = [
        p
        for m in messages
        if m["role"] == "assistant"
        for p in m["content"]
        if p["type"] == "toolCall"
    ]
    calls = [p["name"] for p in parts]
    print("TURN", summary["status"], calls, summary["result"])
    print(
        "DISCOVERY",
        [
            p["arguments"].get("query", "")
            for p in parts
            if p["name"] == "discover_workflows"
        ],
    )
    assert summary["status"] == "succeeded", summary["actions"]
    assert "discover_workflows" in calls
    assert calls.count("start_background_workflow") == 1
    (job,) = [t for t in app.tasks(cid) if t["background_for"] == turn]
    tid = job["id"]
    assert (
        job["workflow_id"] == draft["id"] and job["version_id"] == draft["candidate_id"]
    )
    card = approval(app, cid, tid, "SO-1025")
    assert effects == ["NO-DATA", "SO-1024"] and not job["reported_by"]
    assert submit(app, tid, card, YES) == 200
    verify(app, cid, tid, "SO-1025", binding, check)
    report = app.wait(cid, report_for(app, cid, tid))
    print("REPORT", report["id"], report["result"])
    # Check data and tool effects automatically. Review the printed wording separately.
    assert report["result"].strip()
    assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
    _, follow = app.start(
        "刚才这笔订单还缺几个箱子？只依据刚才的结果回答，不用重查。",
        "follow",
        cid,
    )
    answer = app.wait(cid, follow, seconds=120)["result"]
    print("TURN follow-up", answer)
    assert answer.strip() and not any(
        t["background_for"] == follow for t in app.tasks(cid)
    )
    assert effects == ["NO-DATA", "SO-1024", "SO-1025"]
    print(
        "PASS ordinary order request, one approved lookup, one assistant, "
        "one report, follow-up without another lookup"
    )
    if receipt:
        verify_receipt(app, receipt)
    cid, tid, card = trial("REVOKE", release["revision"])
    app.client.delete(path + "/access/" + grant["grant_id"]).raise_for_status()
    assert submit(app, tid, card, YES) == 200
    app.wait(cid, tid, "failed")
    assert effects == ["NO-DATA", "SO-1024", "SO-1025"]
    print("PASS revoked before approval, no dispatch")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Call the configured model (billable).",
    )
    parser.add_argument(
        "--similar",
        action="store_true",
        help="Publish a competing order receipt and test both requests.",
    )
    args = parser.parse_args()
    options = {}
    if args.live:
        profile, options = route()
        print("MODEL", profile.id)
    else:
        print("MODEL scripted")
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        journal(count=0, manifest=stock, structured=True) as (url, effects, _, _),
    ):
        dsn, db = connect(*pg)
        options["ORCHMESH_MCP_TRUSTED_ORIGINS"] = json.dumps([url.rsplit("/", 1)[0]])
        with (
            db,
            model_server(respond) as model,
            api(
                Path(folder),
                model,
                secrets.token_urlsafe(24),
                dsn,
                overrides=options,
            ) as app,
        ):
            exercise(app, url, effects, similar=args.similar)
            assert bool(model.requests) != args.live


if __name__ == "__main__":
    main()
