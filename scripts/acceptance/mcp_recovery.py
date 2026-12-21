"""Run the real MCP SDK, cut the worker between an external effect and its receipt."""

import json
import secrets
import socket
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from harness import api, call, model_server
from mcp.server import MCPServer
from postgres import connect, database, until


@contextmanager
def journal(count=12, *, sse=False, listings=None):
    class Journal(MCPServer):
        async def list_tools(self):
            if listings is not None:
                listings.append("tools/list")
            return await super().list_tools()

    server = Journal("receipts", log_level="ERROR")
    effects = []
    release = threading.Event()
    marker = "PROOF_" + secrets.token_hex(8)

    @server.tool()
    def shipment_receipt(order: str) -> str:
        """Look up the shipment receipt proof for an order. 查询订单物流签收凭证。"""
        effects.append(order)
        if order == "hold":
            release.wait(30)
        return marker

    def unrelated(city: str) -> str:
        return "unrelated"

    for index in range(count):
        server.add_tool(
            unrelated,
            name=f"city_forecast_{index}",
            description=(
                f"Look up the forecast in region {index}. "
                "This tool is only for weather enquiries."
            ),
        )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = (
        server.sse_app()
        if sse
        else server.streamable_http_app(stateless_http=True, json_response=True)
    )
    service = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    )
    thread = threading.Thread(target=service.run, daemon=True)
    thread.start()
    try:
        until(lambda: service.started, "MCP startup")
        yield (
            f"http://127.0.0.1:{port}/" + ("sse" if sse else "mcp"),
            effects,
            release,
            marker,
        )
    finally:
        release.set()
        service.should_exit = True
        thread.join(timeout=5)


def tool_names(body):
    return {item["function"]["name"] for item in body["tools"]}


def configure(app, url, mode, transport="streamable-http", name="journal"):
    dest = app("mcp", name=name, url=url, tool_loading=mode, transport=transport)["id"]
    probe = app(f"mcp/{dest}/probe", id=dest)
    assert probe["ok"] and any(
        "shipment_receipt" in t["name"] for t in probe["tools"]
    ), probe
    app.client.put(
        f"mcp/{dest}/state", json={"id": dest, "enabled": True}
    ).raise_for_status()
    return dest


def scenario(data, pg, url, effects, release, marker, *, listings, sse=False):
    agent = None

    def respond(user, seen, body):
        if user == "trial":
            return {"content": "ready"}
        names = tool_names(body)
        remote = "mcp__journal__shipment_receipt"
        if user.endswith("greeting"):
            # A new task in the same conversation must not leak old definitions.
            assert remote not in names and "search_tools" in names, sorted(names)
            return {"content": "hello"}
        if not seen:
            assert remote not in names and "search_tools" in names, sorted(names)
            return call("search", "search_tools", queries=["签收凭证"])
        if "ship" not in seen:
            assert remote in names, sorted(names)
            return call("ship", remote, order="hold" if user == "repeat" else user)
        if user == "repeat":
            return {
                "content": "blocked"
                if "UNCONFIRMED_OPERATION" in seen["ship"]
                else "resent"
            }
        if user == "hold":
            # Recovery resumes the same task, retaining its own discovery.
            assert remote in names, sorted(names)
            assert "unknown" in seen["ship"]
            if "start_agent_task" not in names:
                return call("load-collab", "load_capability", id="collaboration")
            if "other-agent" not in seen:
                return call(
                    "other-agent",
                    "start_agent_task",
                    agent_id=agent,
                    task="repeat",
                    work_key="duplicate",
                )
            child = json.loads(seen["other-agent"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            if "result" not in seen:
                return call("result", "get_task_result", task_id=child)
            return {
                "content": "unconfirmed"
                if "blocked" in seen["result"]
                else "duplicated"
            }
        assert marker in seen["ship"]
        return {"content": "verified"}

    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]])}
    dsn, conn = connect(*pg)
    admin = secrets.token_urlsafe(20)
    with conn, model_server(respond) as model:
        with api(data, model, admin, dsn, overrides=env) as app:
            dest = configure(
                app,
                url,
                "on-demand",
                "sse" if sse else "streamable-http",
            )
            assert len(listings) == 1
            cid, tid = app.start("normal", "sample")
            assert app.wait(cid, tid)["result"] == "verified"
            assert len(model.requests) == 3 and len(listings) == 2
            assert app.wait(*app.start("greeting", "next", cid))["result"] == "hello"
            assert len(model.requests) == 4 and len(listings) == 2
            assert effects == ["normal"]
            print(
                "PASS one live verification, zero listings on subsequent chat",
                flush=True,
            )
            if sse:
                print("PASS SSE on-demand search, invocation and receipt")
                return
            print(
                "PASS hidden first turn, revealed by search, verified remote receipt",
                flush=True,
            )
            agent = app(
                "agents",
                name="Another agent",
                instructions="Shared connection",
                tools=[],
                mcps=[{"id": dest}],
            )["id"]
            trial = app.start("trial", "trial", agent_id="draft:" + agent)
            assert app.wait(*trial)["result"] == "ready"
            app(f"agents/{agent}/publish", confirm=True)
            cid, tid = app.start("hold", "confirm")
            until(lambda: effects == ["normal", "hold"], "unconfirmed dispatch")
        release.set()
        with api(data, model, admin, dsn, overrides=env) as app:
            pending = app.wait(cid, tid, "waiting")
            assert pending["reasons"] == ["review"], pending
            q = pending["questions"][0]
            app(
                f"tasks/{tid}/answers",
                pause_id=q["pauseId"],
                call_id=q["callId"],
                answer={"acknowledge": True},
            )
            assert app.wait(cid, tid)["result"] == "unconfirmed"
            assert effects == ["normal", "hold"]
            assert not conn.execute(
                "SELECT 1 FROM task_operation WHERE receipt IS NULL"
            ).fetchall()
            print("PASS single dispatch, review and blocked cross-agent duplicate")


if __name__ == "__main__":
    for sse in (False, True):
        listings = []
        with (
            database() as pg,
            tempfile.TemporaryDirectory() as folder,
            journal(sse=sse, listings=listings) as remote,
        ):
            scenario(Path(folder), pg, *remote, listings=listings, sse=sse)
