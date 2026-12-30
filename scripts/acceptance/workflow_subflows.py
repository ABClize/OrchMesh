"""A parent waits across service restart for a workflow that uses MCP and a Skill."""

import json
import secrets
import tempfile
from pathlib import Path

from background_tasks import report_for
from harness import api, call, model_server
from human_interaction import YES, submit
from mcp_recovery import journal
from postgres import connect, database, until
from workflow_order import (
    approval,
    create_order,
    publish_agent,
    respond,
    stock,
    verify,
)

DRAFTS = "workflows/drafts"


def prepare(app, url):
    binding, check = publish_agent(app)
    draft, path, grant = create_order(app, url, binding)
    trial = app(
        path + "/trials", revision=1, request_id="check", inputs={"order": "SO-1024"}
    )
    cid, tid = trial["conversation_id"], trial["id"]
    assert submit(app, tid, approval(app, cid, tid, "SO-1024"), YES) == 200
    verify(app, cid, tid, "SO-1024", binding, check)
    app(path + "/publish", revision=1, proof_id=tid)
    doc = app(
        DRAFTS,
        name="出货建议",
        description="生成出货单",
        nodes=[
            dict(id="input", operation="input", name="订单", inputs={"order": "text"}),
            dict(
                id="output",
                operation="output",
                name="结论",
                fields={"order": "input.order"},
            ),
        ],
    )
    parent = DRAFTS + "/" + doc["id"]
    ref = next(
        item
        for item in app.get(parent + "/resources")["subflows"]
        if item["workflow_id"] == draft["id"]
    )
    graph = doc["graph"]
    graph["nodes"].insert(
        1,
        dict(
            id="stock",
            name="库存审核",
            operation="subflow",
            subflow=ref,
            fields={"order": "input.order"},
        ),
    )
    graph["nodes"][-1]["fields"] = {
        "shortage": "stock.shortage",
        "stock": "stock.available_boxes",
    }
    app.client.put(parent, json={"graph": graph, "revision": 1}).raise_for_status()
    return parent, binding, check, path + "/access/" + grant["grant_id"]


def review(app, parent, request_id):
    trial = app(
        parent + "/trials",
        revision=2,
        request_id=request_id,
        inputs={"order": "SO-1025"},
    )
    cid, tid = trial["conversation_id"], trial["id"]
    app.wait(cid, tid, "waiting")
    child = until(
        lambda: next((t["id"] for t in app.tasks(cid) if t["parent_id"] == tid), None),
        "child",
    )
    return cid, tid, child, approval(app, cid, child, "SO-1025")


def dispatch(user, seen, body):
    if user.endswith("后台任务回报"):
        assert not body.get("tools") and "shortage · 1" in user
        return {"content": "待补箱，还缺 1 个。"}
    if "请生成出货建议" not in user:
        return respond(user, seen, body)
    if "find" not in seen:
        return call("find", "discover_workflows", query="出货建议")
    (item,) = json.loads(seen["find"])["workflows"]
    if "start" not in seen:
        return call(
            "start",
            "start_background_workflow",
            workflow_id=item["workflow_id"],
            version_id=item["version_id"],
            inputs={"order": "SO-1025"},
        )
    return {"content": "已受理。"}


def main():
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        journal(count=0, manifest=stock, structured=True) as (url, effects, _, _),
        model_server(dispatch) as model,
    ):
        dsn, db = connect(*pg)
        password = secrets.token_urlsafe(24)
        options = {"ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]])}

        def start():
            return api(Path(folder), model, password, dsn, overrides=options)

        with db, start() as app:
            parent, binding, check, grant = prepare(app, url)
            cid, tid, child, card = review(app, parent, "restart")
        with start() as app:
            assert submit(app, child, card, YES) == 200
            verify(app, cid, child, "SO-1025", binding, check)
            app.wait(cid, tid)
            result = app.get("tasks/" + tid)["workflow_steps"][-1]["output"]
            assert result["stock"] == 6 and result["shortage"] == 1
            assert not any(t["kind"] == "report" for t in app.tasks(cid))
            assert effects == ["SO-1024", "SO-1025"]
            print(
                "PASS nested approval recovery, MCP once, assistant Skill, typed output"
            )
            proof = tid
            cid, tid, child, card = review(app, parent, "cancel")
            app(f"conversations/{cid}/stop", task_id=tid)
            app.wait(cid, tid, "cancelled")
            app.wait(cid, child, "cancelled")
            assert submit(app, child, card, YES) == 409
            published = app(parent + "/publish", revision=2, proof_id=proof)

            def background(key):
                cid, turn = app.start(
                    "[OrchMesh 子流程验收] 请生成出货建议 SO-1025", key
                )
                app.wait(cid, turn)
                (root,) = [t for t in app.tasks(cid) if t["background_for"] == turn]
                assert root["version_id"] == published["current_version"]
                tid = root["id"]
                app.wait(cid, tid, "waiting")
                (child,) = [t["id"] for t in app.tasks(cid) if t["parent_id"] == tid]
                return cid, tid, child, approval(app, cid, child, "SO-1025")

            cid, tid, child, card = background("dispatch")
            assert submit(app, child, card, YES) == 200
            verify(app, cid, child, "SO-1025", binding, check)
            app.wait(cid, tid)
            report = app.wait(cid, report_for(app, cid, tid))
            assert report["result"] == "待补箱，还缺 1 个。"
            assert len([t for t in app.tasks(cid) if t["kind"] == "report"]) == 1
            print("PASS nested workflow reports once to its conversation")
            cid, tid, child, card = background("emergency")
            app.client.delete(grant, params={"emergency": True}).raise_for_status()
            app.wait(cid, tid, "cancelled")
            app.wait(cid, child, "cancelled")
            assert submit(app, child, card, YES) == 409
            assert effects == ["SO-1024", "SO-1025", "SO-1025"]
            print("PASS parent stop and nested emergency revocation prevent dispatch")


if __name__ == "__main__":
    main()
