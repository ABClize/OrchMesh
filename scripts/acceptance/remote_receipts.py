"""Verified read-back from an explicitly configured MCP receiver. No resubmission."""

import hashlib
import json
import secrets
import tempfile
from pathlib import Path
from threading import Event

from harness import api, call, model_server
from human_interaction import ACK, submit
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp_recovery import configure, journal_env, serve_mcp, tool_names
from postgres import connect, database, until

WRITE = "shipment_receipt"
LOOKUP = "lookup_receipt"
WRITER = "mcp__journal__" + WRITE


class Receiver:
    """State belongs to a separate process from the worker that we kill."""

    def __init__(self):
        self.sends = []
        self.orders = {}
        self.reads = []
        self.release = Event()
        self.server = MCPServer("receiver", log_level="ERROR")
        self.server.add_tool(self.create, name=WRITE)
        self.server.add_tool(self.lookup, name=LOOKUP)

    def create(self, ctx: Context, order: str) -> str:
        """登记订单，返回签收凭证。"""
        operation_id = ctx.request_context.meta["orchmesh.dev/operation"]
        self.sends.append(operation_id)
        self.orders[operation_id] = order
        if order == "lost":
            self.release.wait(60)
        raise ValueError("Error after commit")

    def lookup(self, operation_id: str) -> dict:
        self.reads.append(operation_id)
        order = self.orders[operation_id]
        if order == "revoked":
            self.release.wait(30)
        if order == "absent":
            return {"state": "absent"}
        if order == "unavailable":
            raise ValueError("No read available")
        canonical = json.dumps(
            [{"order": order}],
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        return {
            "state": "committed",
            "operation_id": "different" if order == "different" else operation_id,
            "tool": "other" if order == "wrong-tool" else WRITE,
            "request_hash": "bad"
            if order == "wrong-target"
            else hashlib.sha256(canonical).hexdigest(),
            "result": "ticket-" + order,
        }


def respond(user, seen, body):
    assert "mcp__journal__" + LOOKUP not in tool_names(body)
    order = user.rsplit("用户请求：\n", 1)[-1]
    if "search" not in seen:
        return call("search", "search_tools", queries=["签收凭证", LOOKUP])
    if "send" not in seen:
        assert WRITER in tool_names(body)
        return call("send", WRITER, order=order)
    return {"content": "unknown" if "unknown" in seen["send"] else seen["send"]}


def run(pg, data, model, receiver, url):
    env = {
        **journal_env(url),
        "ORCHMESH_MCP_RECEIPT_TOOLS": json.dumps({url: {WRITE: LOOKUP}}),
    }
    password = secrets.token_urlsafe(24)
    dsn, db = connect(*pg)

    def operation(tid):
        (op,) = db.execute(
            "SELECT * FROM task_operation WHERE task_id=%s AND tool=%s",
            (tid, WRITER),
        ).fetchall()
        assert op["lookup_tool"] == LOOKUP
        return op

    with api(data, model, password, dsn, overrides=env) as app:
        dest = configure(app, url, "on-demand")
        cid, tid = app.start("lost", "kill-after-write")
        until(lambda: receiver.sends, "receiver commit")
        pending = operation(tid)
        assert pending["receipt"] is None and not receiver.reads
        assert receiver.sends == [pending["operation_id"]]

    receiver.release.set()
    with db, api(data, model, password, dsn, overrides=env) as app:
        assert app.wait(cid, tid)["result"] == "ticket-lost"
        assert receiver.reads == receiver.sends == [pending["operation_id"]]
        assert operation(tid)["receipt"] == {
            "result": "ticket-lost",
            "via_lookup": True,
        }
        assert not app.get(f"conversations/{cid}")["notices"]
        print("PASS killed after commit, one write, one verified lookup", flush=True)

        for order in (
            "error",
            "absent",
            "different",
            "wrong-tool",
            "wrong-target",
            "unavailable",
        ):
            before = len(receiver.sends)
            cid, tid = app.start(order, order)
            if order == "error":
                assert app.wait(cid, tid)["result"] == "ticket-error"
                assert operation(tid)["receipt"]["via_lookup"]
            else:
                (review,) = app.wait(cid, tid, "waiting")["actions"]
                assert review["kind"] == "review"
                assert submit(app, tid, review, ACK) == 200
                assert app.wait(cid, tid)["result"] == "unknown"
                assert operation(tid)["receipt"] is None
                assert "ticket-" not in str(app.get(f"tasks/{tid}")["messages"])
            assert len(receiver.sends) == before + 1
            assert receiver.reads == receiver.sends
            assert receiver.sends[-1] == operation(tid)["operation_id"]
        print(
            "PASS error, missing or mismatched proof and query outage, no second write"
        )

        receiver.release.clear()
        before = len(receiver.reads)
        cid, tid = app.start("revoked", "revoke-during-lookup")
        until(lambda: len(receiver.reads) > before, "in-flight receipt lookup")
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": False}
        ).raise_for_status()
        receiver.release.set()
        (review,) = app.wait(cid, tid, "waiting")["actions"]
        assert review["kind"] == "review"
        assert operation(tid)["receipt"] is None
        assert submit(app, tid, review, ACK) == 200
        assert app.wait(cid, tid)["result"] == "unknown"
        assert "ticket-revoked" not in str(app.get(f"tasks/{tid}"))
        assert len(receiver.sends) == before + 1 and receiver.reads == receiver.sends
        print("PASS revoked during lookup, no stale disclosure or resubmission")


if __name__ == "__main__":
    receiver = Receiver()
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
        serve_mcp(receiver.server, release=receiver.release) as url,
    ):
        run(pg, Path(folder), model, receiver, url)
