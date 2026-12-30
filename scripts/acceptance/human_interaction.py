"""Approval and review against a real local MCP endpoint, API, DBOS and PostgreSQL."""

import json
import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from harness import api, batch, call, model_server
from mcp_recovery import configure, journal, journal_env
from postgres import connect, database, docker, until
from runtime_recovery import ask

REMOTE = "mcp__journal__shipment_receipt"
YES = {"kind": "approval", "approved": True}
NO = {"kind": "approval", "approved": False, "reason": "DRAFT_ONLY"}
EAST = {"kind": "question", "answers": [{"id": "city", "selected": ["East"]}]}
ACK = {"kind": "review", "acknowledge": True}


class Scenario:
    def __init__(self):
        self.done = {}

    def __call__(self, user, seen, body):
        order = user.rsplit("用户请求：\n", 1)[-1]
        if order.endswith("FOLLOW_UP"):
            return {"content": "NEXT"}
        if "lookup" not in seen:
            return call("lookup", "search_tools", queries=["签收凭证"])
        if "ship" not in seen:
            if order == "SOLO":
                return call("ship", REMOTE, order="committed-error")
            calls = [ask("city"), call("ship", REMOTE, order=order)]
            if order == "ALLOW":
                calls.append(call("duplicate", REMOTE, order=order))
            return batch(*calls)
        if order in ("DENY", "EXPIRED", "DELAYED") and "repeat" not in seen:
            return call("repeat", REMOTE, order=order)
        self.done[order] = seen
        return {"content": "DONE"}


def submit(app, tid, action, answer):
    return app.client.post(
        f"tasks/{tid}/answers",
        json={
            "pause_id": action["pause_id"],
            "call_id": action["call_id"],
            "answer": answer,
        },
    ).status_code


def pending(app, cid, tid):
    rows = app.wait(cid, tid, "waiting")["actions"]
    (group,) = app.get(f"conversations/{cid}")["pending_actions"]
    assert group["task_id"] == tid and group["actions"] == rows
    assert app.get(f"tasks/{tid}")["actions"] == rows
    assert len(rows) == len({row["kind"] for row in rows})
    return {row["kind"]: row for row in rows}


def propose(app, db, order):
    cid, tid = app.start(order, order)
    items = pending(app, cid, tid)
    assert set(items) == {"question", "approval"}
    approval, question = items["approval"], items["question"]
    assert approval["pause_id"] == question["pause_id"]
    assert approval["call_id"] == "ship" and question["call_id"] == "city"
    assert approval["tool"] == REMOTE and approval["connection"] == "journal"
    assert "127.0.0.1" in approval["host"]
    assert json.loads(approval["arguments"]) == {"order": order}
    assert approval["deadline"] and question["deadline"]
    assert not db.execute(
        "SELECT 1 FROM task_operation WHERE task_id=%s AND tool=%s", (tid, REMOTE)
    ).fetchone()
    return cid, tid, approval, question


def check_notice(app, cid, tid, review, *, acknowledged):
    snapshot = app.get(f"conversations/{cid}")
    assert not snapshot["pending_actions"]
    (notice,) = snapshot["notices"]
    assert notice["task_id"] == tid
    assert notice["operation_id"] == review["operation_id"]
    assert notice["tool"] == REMOTE and notice["acknowledged"] is acknowledged
    assert notice["registered_at"] and notice["name"]
    assert app.get(f"tasks/{tid}")["notices"] == [notice]
    assert submit(app, tid, review, ACK) == (200 if acknowledged else 409)


def run(pg, data, model, remote):
    url, effects, release, marker = remote
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]])}
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        dest = configure(app, url, "on-demand")
        cid, tid, approval, question = propose(app, db, "DENY")
        for bad in (
            EAST,
            ACK,
            {"kind": "approval", "approved": 1},
            {**YES, "override_args": {"order": "other"}},
            {**YES, "reason": "not a denial"},
        ):
            assert submit(app, tid, approval, bad) == 422
        assert submit(app, tid, question, YES) == 422
        assert submit(app, tid, approval, NO) == 200
        assert submit(app, tid, question, EAST) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        seen = model.scenario.done["DENY"]
        assert "用户已在审批卡上拒绝" in seen["ship"]
        assert "DRAFT_ONLY" in seen["ship"] and "APPROVAL_DENIED" in seen["repeat"]
        assert not effects and not app.get(f"conversations/{cid}")["notices"]
        print(
            "PASS typed decisions, refusal reaches model, no repeat prompt or dispatch"
        )

        cid, tid, approval, question = propose(app, db, "ALLOW")
        barrier = Barrier(2)

        def approve(_):
            barrier.wait(6)
            return submit(app, tid, approval, YES)

        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(approve, range(2))) == [200, 200]
        assert submit(app, tid, approval, NO) == 409
        assert pending(app, cid, tid) == {"question": question}
        (row,) = db.execute(
            "SELECT resolution FROM pending_action WHERE task_id=%s "
            "AND call_id='ship' AND kind='approval'",
            (tid,),
        ).fetchall()
        assert row["resolution"]["answer"] == YES
        assert row["resolution"]["answered_by"] == app.get("me")["id"]
        assert not effects

    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        assert pending(app, cid, tid) == {"question": question}
        assert not effects
        assert submit(app, tid, question, EAST) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert effects == ["ALLOW"]
        seen = model.scenario.done["ALLOW"]
        assert marker in seen["ship"] and "East" in seen["city"]
        assert marker not in seen["duplicate"]
        assert submit(app, tid, approval, YES) == 200
        print("PASS duplicate approval, PG/worker restart, one dispatch")

        cid, tid, approval, question = propose(app, db, "STOP")
        assert submit(app, tid, approval, YES) == 200
        app(f"conversations/{cid}/stop", task_id=tid)
        app.wait(cid, tid, "cancelled")
        assert submit(app, tid, question, EAST) == 409
        assert effects == ["ALLOW"] and not app.get(f"conversations/{cid}")["notices"]
        print("PASS approval followed by stop while still waiting, no dispatch")

        cid, tid, approval, question = propose(app, db, "hold")
        assert submit(app, tid, question, EAST) == 200
        assert submit(app, tid, approval, YES) == 200
        until(lambda: effects == ["ALLOW", "hold"], "approved dispatch")
        assert not app.get(f"conversations/{cid}")["notices"]

    # The service died before the local endpoint could return its receipt.
    release.set()
    env["ORCHMESH_APPROVAL_TIMEOUT"] = "3"
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        review = pending(app, cid, tid)["review"]
        assert review["call_id"] == approval["call_id"]
        assert review["pause_id"] != approval["pause_id"]
        (notice,) = app.get(f"conversations/{cid}")["notices"]
        assert notice["operation_id"] == review["operation_id"]
        assert not notice["acknowledged"]
        assert submit(app, tid, approval, YES) == 200
        assert submit(app, tid, review, YES) == 422
        assert pending(app, cid, tid) == {"review": review}
        assert submit(app, tid, review, ACK) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert "unknown" in model.scenario.done["hold"]["ship"]
        assert effects == ["ALLOW", "hold"]
        check_notice(app, cid, tid, review, acknowledged=True)
        other = app("conversations")["id"]
        assert not app.get(f"conversations/{other}")["notices"]
        assert app.wait(*app.start("FOLLOW_UP", "follow", cid))["result"] == "NEXT"
        check_notice(app, cid, tid, review, acknowledged=True)
        print("PASS lost receipt, stale approval blocked, warning persists")

        cid, tid, approval, question = propose(app, db, "EXPIRED")
        assert submit(app, tid, question, EAST) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert submit(app, tid, approval, YES) == 409
        seen = model.scenario.done["EXPIRED"]
        assert "过期" in seen["ship"] and "APPROVAL_DENIED" in seen["repeat"]
        assert effects == ["ALLOW", "hold"]

        cid, tid, approval, question = propose(app, db, "DELAYED")
        assert submit(app, tid, approval, YES) == 200
        until(
            lambda: db.execute(
                "SELECT 1 FROM pending_action WHERE task_id=%s AND kind='approval' "
                "AND deadline <= clock_timestamp()",
                (tid,),
            ).fetchone(),
            "approval expiry before the last answer",
        )
        assert submit(app, tid, question, EAST) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        seen = model.scenario.done["DELAYED"]
        assert "过期" in seen["ship"] and "APPROVAL_DENIED" in seen["repeat"]
        assert effects == ["ALLOW", "hold"]
        print(
            "PASS missing and already submitted approval both expire without dispatch"
        )

        cid, tid, approval, question = propose(app, db, "REVOKE")
        assert submit(app, tid, approval, YES) == 200
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": False}
        ).raise_for_status()
        assert submit(app, tid, question, EAST) == 200
        # Pydantic AI can continue after a missing tool. The revoked operation
        # itself must never reserve an intent or reach the server.
        assert app.wait(cid, tid)["result"] == "DONE"
        refused = model.scenario.done["REVOKE"]["ship"]
        assert "Unknown tool" in refused or "MCP_REVOKED" in refused, refused
        assert not db.execute(
            "SELECT 1 FROM task_operation WHERE task_id=%s AND tool=%s", (tid, REMOTE)
        ).fetchone()
        assert effects == ["ALLOW", "hold"]
        print("PASS connection withdrawn after approval, no dispatch")

        # With only one approval, there is no sibling result to append.
        # Persist the switch to review even though the history head is unchanged.
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": True}
        ).raise_for_status()
        cid, tid = app.start("SOLO", "solo")
        approval = pending(app, cid, tid)["approval"]
        calls = len(model.requests)
        assert submit(app, tid, approval, YES) == 200
        review = until(
            lambda: next(
                (
                    a
                    for a in app.get(f"tasks/{tid}")["actions"]
                    if a["kind"] == "review"
                ),
                None,
            ),
            "single approval switches to review",
        )
        assert review["call_id"] == approval["call_id"]
        assert review["pause_id"] != approval["pause_id"]
        assert effects.count("committed-error") == 1 and len(model.requests) == calls

    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        assert pending(app, cid, tid) == {"review": review}
        assert submit(app, tid, review, YES) == 422
        assert submit(app, tid, review, ACK) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert "unknown" in model.scenario.done["SOLO"]["ship"]
        assert effects.count("committed-error") == 1
        check_notice(app, cid, tid, review, acknowledged=True)
        print("PASS single approval, missing receipt, restart, review without resend")

    # The test endpoint commits then errors. A simultaneous question must not
    # make its missing receipt disappear when the pause closes.
    env = {**journal_env(url), "ORCHMESH_QUESTION_TIMEOUT": "4"}
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": True}
        ).raise_for_status()
        for end in ("cancelled", "expired"):
            cid, tid = app.start("committed-error", end)
            items = pending(app, cid, tid)
            assert set(items) == {"review", "question"}
            if end == "cancelled":
                app(f"conversations/{cid}/stop", task_id=tid)
            ended = app.wait(cid, tid, end)
            assert not ended["actions"] and not ended["reasons"]
            check_notice(app, cid, tid, items["review"], acknowledged=False)
        assert effects == ["ALLOW", "hold"] + ["committed-error"] * 3
        print("PASS warnings survive cancellation and question timeout")

        # The trusted lookup runs before the human answers. A successful
        # receipt may already be present in the saved Harness conversation.
        cid, tid = app.start("READ_THEN_REVOKE", "before-withdrawal")
        items = pending(app, cid, tid)
        assert set(items) == {"question"} and effects.count("READ_THEN_REVOKE") == 1
        calls = len(model.requests)
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": False}
        ).raise_for_status()
        assert submit(app, tid, items["question"], EAST) == 200
        ended = app.wait(cid, tid, "failed")
        assert len(model.requests) == calls and effects.count("READ_THEN_REVOKE") == 1
        assert "授权" in ended["error"] and not ended["result"], ended["error"]
        print("PASS revoked after receipt, no further model call or result")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
        journal() as remote,
    ):
        run(pg, Path(folder), model, remote)
