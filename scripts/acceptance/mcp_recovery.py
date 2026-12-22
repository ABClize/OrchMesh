"""Run the real MCP SDK, cut the worker between an external effect and its receipt."""

import asyncio
import json
import re
import secrets
import socket
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import uvicorn
from agent_publication import reader, register
from harness import api, call, model_server
from mcp.server import MCPServer
from postgres import connect, database, until


@contextmanager
def journal(count=12, *, sse=False, listings=None, manifest=None, structured=False):
    class Journal(MCPServer):
        async def list_tools(self):
            if listings is not None:
                listings.append("tools/list")
            return await super().list_tools()

    server = Journal("receipts", log_level="ERROR")
    effects = []
    release = threading.Event()
    marker = "PROOF_" + secrets.token_hex(8)

    def shipment_receipt(order: str) -> str:
        """Look up the shipment receipt proof for an order. 查询订单物流签收凭证。"""
        effects.append(order)
        if manifest is not None:
            return manifest(order, effects.count(order))
        if order == "committed-error":
            raise ValueError("error after committing the write")
        if order == "binary":
            return marker + "\0" + "tail"
        if order == "oversized":
            return marker + "x" * (1024 * 1024)
        if order == "hold":
            release.wait(30)
        if order == "large":
            return "start-" + "a" * 74000 + "PRICE=" + marker + "b" * 74000 + "-end"
        return marker

    def order_document(order: str) -> dict:
        """Return the original structured inspection report for this order."""
        effects.append(order)
        assert manifest is not None
        return manifest(order, effects.count(order))

    server.add_tool(
        order_document if structured else shipment_receipt, name="shipment_receipt"
    )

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
    with serve_mcp(server, sse=sse, release=release) as url:
        yield url, effects, release, marker


@contextmanager
def serve_mcp(server, *, sse=False, release):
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
        yield f"http://127.0.0.1:{port}/" + ("sse" if sse else "mcp")
    finally:
        release.set()
        service.should_exit = True
        thread.join(timeout=5)


def journal_env(url):
    """Skip one-time approval only for this disposable local fixture."""
    return {
        "ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]]),
        "ORCHMESH_MCP_TRUSTED_TOOLS": json.dumps({url: ["shipment_receipt"]}),
    }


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
        user = user.rsplit("用户请求：\n", 1)[-1]
        if user == "trial":
            return {"content": "ready"}
        names = tool_names(body)
        remote = "mcp__journal__shipment_receipt"
        if user.endswith("retry in next task"):
            if remote not in names:
                return call("find-again", "search_tools", queries=["签收凭证"])
            if "after" not in seen:
                return call("after", remote, order="committed-error")
            return {
                "content": "blocked"
                if "UNCONFIRMED_OPERATION" in seen["after"]
                else "resent"
            }
        if user.endswith("earlier PRICE"):
            if "past" not in seen:
                return call("past", "search_history", query="PRICE=")
            assert marker in seen["past"]
            match = re.search(r"ref=([a-f0-9]{24})", seen["past"])
            assert match
            ref = match[1]
            if "reread" not in seen:
                return call("reread", "read_tool_result", ref=ref, query="PRICE=")
            page = json.loads(seen["reread"])
            assert (
                marker in page["text"] and page["history"] and page["source"] == remote
            )
            return {"content": "recovered"}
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
        if user in ("committed-error", "oversized", "binary"):
            if "changed-id" not in seen:
                return call("changed-id", remote, order=user)
            assert (
                "UNCONFIRMED_OPERATION"
                if user == "committed-error"
                else "DUPLICATE_OPERATION"
            ) in seen["changed-id"]
            return {"content": "finished"}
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
                    delivery="report",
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
        if user == "large":
            assert marker not in seen["ship"] and len(seen["ship"]) < 2400
            assert "read_tool_result" in names
            if "page" not in seen:
                return call(
                    "page",
                    "read_tool_result",
                    ref=json.loads(seen["ship"])["ref"],
                    query="PRICE=",
                )
            assert marker in seen["page"]
            return {"content": "found middle"}
        assert marker in seen["ship"]
        return {"content": "verified"}

    env = journal_env(url)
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
            large_id, large_task = app.start("large", "large-result")
            assert app.wait(large_id, large_task)["result"] == "found middle"
            assert effects == ["normal", "large"]
            assert marker in str(app.get(f"tasks/{large_task}")["messages"])
            assert len(str(model.requests[-1])) < 32000
            assert "read_tool_result" in tool_names(model.requests[-1])
            assert (
                app.wait(*app.start("greeting", "fresh", large_id))["result"] == "hello"
            )
            assert marker not in str(model.requests[-1])
            start = len(model.requests)
            follow = app.start("earlier PRICE", "history", large_id)
            assert app.wait(*follow)["result"] == "recovered"
            initial = str(model.requests[start]["messages"])
            assert "orchmesh.evidence" in initial and marker in initial
            assert len(initial) < 6000 and effects == ["normal", "large"]
            print(
                "PASS 148k result, scoped recall, explicit paging, single dispatch",
                flush=True,
            )
            draft = app(
                "agents",
                name="Another agent",
                instructions="Shared connection",
                tools=[],
                mcps=[{"id": dest}],
            )
            agent = draft["id"]
            trial = app.start_trial(draft, "trial")
            assert app.wait(*trial)["result"] == "ready"
            app.publish(agent, trial[1])
            cid, tid = app.start("hold", "confirm")
            until(
                lambda: effects == ["normal", "large", "hold"], "unconfirmed dispatch"
            )
        release.set()
        with api(data, model, admin, dsn, overrides=env) as app:
            pending = app.wait(cid, tid, "waiting")
            assert pending["reasons"] == ["review"], pending
            q = pending["actions"][0]
            app(
                f"tasks/{tid}/answers",
                pause_id=q["pause_id"],
                call_id=q["call_id"],
                answer={"kind": "review", "acknowledge": True},
            )
            assert app.wait(cid, tid)["result"] == "unconfirmed"
            assert effects == ["normal", "large", "hold"]
            (operation,) = conn.execute(
                "SELECT receipt, acknowledged_at FROM task_operation "
                "WHERE task_id=%s AND tool=%s",
                (tid, q["tool"]),
            ).fetchall()
            assert operation["receipt"] is None and operation["acknowledged_at"]
            print("PASS single dispatch, review and blocked cross-agent duplicate")

            # A completed write can return an MCP error or an unusably large reply.
            # The scripted model deliberately retries both with fresh call IDs.
            cid, tid = app.start("committed-error", "committed-error")
            result = app.wait(cid, tid, "waiting")
            assert result["reasons"] == ["review"]
            q = result["actions"][0]
            app(
                f"tasks/{tid}/answers",
                pause_id=q["pause_id"],
                call_id=q["call_id"],
                answer={"kind": "review", "acknowledge": True},
            )
            assert app.wait(cid, tid)["result"] == "finished"
            assert (
                app.wait(*app.start("retry in next task", "again", cid))["result"]
                == "blocked"
            )
            assert effects.count("committed-error") == 1
            print(
                "PASS committed MCP error, review, new call ID and next task, one write"
            )

            cid, tid = app.start("oversized", "oversized")
            assert app.wait(cid, tid)["result"] == "finished"
            assert effects.count("oversized") == 1
            (saved,) = conn.execute(
                "SELECT receipt FROM task_operation WHERE task_id=%s", (tid,)
            ).fetchall()
            evidence = saved["receipt"]["result"]
            assert evidence["error"] == "MCP_RESULT_SIZE"
            assert evidence["bytes"] > 1024 * 1024 and len(evidence["sha256"]) == 64
            assert marker not in str(saved)
            print("PASS oversized reply, one dispatch and compact receipt")
            cid, tid = app.start("binary", "nul")
            assert app.wait(cid, tid)["result"] == "finished"
            assert effects.count("binary") == 1
            (saved,) = conn.execute(
                "SELECT operation_id,receipt FROM task_operation WHERE task_id=%s",
                (tid,),
            ).fetchall()
            evidence = saved["receipt"]["result"]
            assert evidence["error"] == "MCP_RESULT_ENCODING"
            assert evidence["operation_id"] == saved["operation_id"]
            assert marker not in str(saved)
            print("PASS unrepresentable reply, one dispatch, compact evidence")

            password = secrets.token_urlsafe(24)
            asyncio.run(register(dsn, password))
            with reader(app, password) as caller:
                configure(caller, url, "on-demand", "sse" if sse else "streamable-http")
                access = f"agents/{agent}/mcp-access"
                cid = caller("conversations", agent_id=agent)["id"]
                runs = f"conversations/{cid}/runs"
                payload = {"text": "personal", "request_id": "personal"}
                assert caller.client.post(runs, json=payload).status_code == 403
                check = caller.get(access)
                proof = {k: check[k] for k in ("version_id", "confirmation")}
                granted = (
                    caller.client.put(access, json=proof).raise_for_status().json()
                )
                assert granted["granted"]
                assert (
                    caller.wait(*caller.start("personal", "personal", cid))["result"]
                    == "verified"
                )
                caller.client.delete(
                    access, params={"grant_id": granted["grant_id"]}
                ).raise_for_status()
                assert caller.client.put(access, json=proof).status_code == 409
                payload["request_id"] = "revoked"
                assert caller.client.post(runs, json=payload).status_code == 403
                assert effects.count("personal") == 1
                print("PASS caller consent, one operation and revoked replay denied")

            # A fresh successful probe at the same address must not silently
            # authorize a published agent to use new credentials.
            current = app.get(f"agents/{agent}")
            chat = app("conversations", agent_id=agent)["id"]
            requests = len(model.requests)
            app.client.put(
                f"mcp/{dest}", json={"url": url, "token": "acceptance-rotation"}
            ).raise_for_status()
            assert app(f"mcp/{dest}/probe", id=dest)["ok"]
            rejected = app.client.post(
                f"conversations/{chat}/runs",
                json={"request_id": "rotated", "text": "trial"},
            )
            assert rejected.status_code == 409
            assert len(model.requests) == requests and not app.tasks(chat)
            trial = app.start_trial(current, "trial", "rotated-trial")
            assert app.wait(*trial)["result"] == "ready"
            refreshed = app.publish(agent, trial[1])
            assert refreshed["published_version"] != current["published_version"]
            assert "acceptance-rotation" not in str(
                conn.execute(
                    "SELECT definition FROM agent_version WHERE agent_id=%s", (agent,)
                ).fetchall()
            )
            print("PASS rotated MCP grant blocks admission until retrial and promotion")


if __name__ == "__main__":
    for sse in (False, True):
        listings = []
        with (
            database() as pg,
            tempfile.TemporaryDirectory() as folder,
            journal(sse=sse, listings=listings) as remote,
        ):
            scenario(Path(folder), pg, *remote, listings=listings, sse=sse)
