"""End-to-end direct workflow MCP calls. A disposable receiver records each write."""

import argparse
import json
import secrets
import tempfile
from pathlib import Path

from background_tasks import report_for
from harness import api, call, model_server
from human_interaction import ACK, NO, YES, submit
from mcp_recovery import configure, serve_mcp
from postgres import connect, database, until
from remote_receipts import LOOKUP, WRITE, Receiver

DRAFTS = "workflows/drafts"
NAME = "签收登记"


def graph(choice):
    return {
        "name": NAME,
        "description": "按订单号登记一次签收并返回凭证。",
        "nodes": [
            {
                "id": "input",
                "name": "订单输入",
                "operation": "input",
                "inputs": {"code": "text"},
                "x": 0,
            },
            {
                "id": "register",
                "name": "登记签收",
                "operation": "mcp",
                "tool": choice,
                "fields": {"order": "input.code"},
                "x": 380,
            },
            {
                "id": "output",
                "name": "签收凭证",
                "operation": "output",
                "fields": {"ticket": "register.result"},
                "x": 760,
            },
        ],
    }


def respond(user, seen, body):
    if user.endswith("后台任务回报"):
        assert not body.get("tools") and "ticket-lost" in user
        return {"content": "登记成功，凭证 ticket-lost。"}
    if "find" not in seen:
        return call("find", "discover_workflows", query=NAME)
    (item,) = json.loads(seen["find"])["workflows"]
    if "submit" not in seen:
        return call(
            "submit",
            "start_background_workflow",
            workflow_id=item["workflow_id"],
            version_id=item["version_id"],
            inputs={"code": "lost"},
        )
    return {"content": "已受理"}


def prepare(app, url):
    server = configure(app, url, "on-demand")
    app.client.put(
        f"mcp/{server}/state", json={"id": server, "enabled": False}
    ).raise_for_status()
    (choice,) = app.get(DRAFTS + "/tools")
    assert choice["name"] == WRITE
    draft = app(DRAFTS, **graph(choice))
    path = DRAFTS + "/" + draft["id"]
    consent = {
        "revision": draft["revision"],
        "version_id": draft["candidate_id"],
        "tools": {"register": choice["key"]},
    }
    return path, consent


def pending(app, path, code):
    trial = app(
        path + "/trials", revision=1, request_id="direct-" + code, inputs={"code": code}
    )
    cid, tid = trial["conversation_id"], trial["id"]
    (action,) = app.wait(cid, tid, "waiting")["actions"]
    assert action["kind"] == "approval" and json.loads(action["arguments"]) == {
        "order": code
    }
    return cid, tid, action


def run(pg, data, model, receiver, url, options):
    password = secrets.token_urlsafe(24)
    dsn, db = connect(*pg)
    env = {
        **options,
        "ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]]),
        "ORCHMESH_MCP_RECEIPT_TOOLS": json.dumps({url: {WRITE: LOOKUP}}),
        "ORCHMESH_APPROVAL_TIMEOUT": "4",
    }
    with db, api(data, model, password, dsn, overrides=env) as app:
        path, consent = prepare(app, url)
        grants = path + "/access"
        grant = app(grants, **consent)
        cid, tid, action = pending(app, path, "denied")
        assert submit(app, tid, action, NO) == 200
        denied = app.wait(cid, tid, "failed")
        assert (
            "用户已在审批卡上拒绝" in denied["error"] and "过期" not in denied["error"]
        )
        assert NO["reason"] not in json.dumps(denied, ensure_ascii=False)
        cid, tid, action = pending(app, path, "expired")
        expired = app.wait(cid, tid, "failed")
        assert "过期" in expired["error"] and "拒绝" not in expired["error"]
        assert submit(app, tid, action, YES) == 409
        cid, tid, action = pending(app, path, "revoked")
        app.client.delete(grants + "/" + grant["grant_id"]).raise_for_status()
        grant = app(grants, **consent)
        assert submit(app, tid, action, YES) == 200
        app.wait(cid, tid, "failed")
        cid, tid, action = pending(app, path, "stop")
        stopping = (
            app.client.delete(
                grants + "/" + grant["grant_id"], params={"emergency": True}
            )
            .raise_for_status()
            .json()
        )
        assert stopping["stopping"] == 1
        app.wait(cid, tid, "cancelled")
        assert submit(app, tid, action, YES) == 409
        assert not receiver.sends and not model.requests
        print(
            "PASS denied, expired, revoked and emergency stop, zero sends", flush=True
        )

        app(grants, **consent)
        cid, tid, action = pending(app, path, "absent")
        assert submit(app, tid, action, YES) == 200

        def review():
            actions = app.get("tasks/" + tid)["actions"]
            return next((a for a in actions if a["kind"] == "review"), None)

        card = until(review, "unknown outcome")
        assert submit(app, tid, card, ACK) == 200
        app.wait(cid, tid, "failed")
        denied = app.client.post(
            path + "/publish", json={"revision": 1, "proof_id": tid}
        )
        assert denied.status_code == 409
        assert len(receiver.sends) == 1 and receiver.reads == receiver.sends
        print(
            "PASS unverified receipt, one dispatch, acknowledgement cannot publish",
            flush=True,
        )
        cid, tid, action = pending(app, path, "example")
        assert submit(app, tid, action, YES) == 200
        assert "ticket-example" in app.wait(cid, tid)["result"]
        assert not model.requests
        live = app(path + "/publish", revision=1, proof_id=tid)
        cid, turn = app.start(
            "[OrchMesh 工具验收] 请实际调用我发布的签收登记工作流，"
            "订单号 code 是小写英文 lost。",
            "lost-order",
        )
        app.wait(cid, turn, seconds=120)
        (job,) = [t for t in app.tasks(cid) if t["background_for"] == turn]
        assert job["version_id"] == live["current_version"] == consent["version_id"]
        tid = job["id"]
        (action,) = app.wait(cid, tid, "waiting")["actions"]
        assert json.loads(action["arguments"]) == {"order": "lost"}
        assert submit(app, tid, action, YES) == 200
        until(lambda: len(receiver.sends) == 3, "committed external operation")
        assert len(receiver.reads) == 2

    receiver.release.set()
    with api(data, model, password, dsn, overrides=env) as app:
        assert "ticket-lost" in app.wait(cid, tid)["result"]
        assert list(receiver.orders.values()) == ["absent", "example", "lost"]
        assert len(receiver.sends) == 3 and receiver.reads == receiver.sends
        report = app.wait(cid, report_for(app, cid, tid))
        assert "ticket-lost" in report["result"]
        assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
        print(
            "PASS published workflow, killed after commit, "
            "one dispatch, one verified lookup, one report"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Use the configured model for dispatch (billable)",
    )
    args = parser.parse_args()
    options = {}
    if args.live:
        from live_model import route

        profile, options = route()
        print("Live model", profile.id, flush=True)
    receiver = Receiver()
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
        serve_mcp(receiver.server, release=receiver.release) as url,
    ):
        run(pg, Path(folder), model, receiver, url, options)
