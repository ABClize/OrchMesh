"""Fault injection against real OrchMesh, loopback MCP, synthetic orders only."""

import asyncio
import json
import secrets
import socket
import sqlite3
import sys
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import uvicorn
from context_service import api, call, connect, database, dump, model_server, until
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from orchmesh.platform.coordination import Claim
from orchmesh.platform.operations import record
from psycopg.rows import dict_row
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

TOOL = "mcp__journal__create_ticket"
META = "orchmesh.test/operation"
ACK = {"acknowledge": True}


class Journal:
    """Separate receiver. A unique key and the effect commit on the same DB row."""

    def __init__(self, root):
        self.path = root / "receiver.sqlite"
        self.sent = []
        self.queries = []
        self.started = threading.Event()
        self.checking = threading.Event()
        self.allow_lookup = threading.Event()
        self.release = threading.Event()
        self.finished = threading.Event()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE tickets(k TEXT PRIMARY KEY, name TEXT, proof TEXT)"
            )

    def count(self, name):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(
                "SELECT count(*) FROM tickets WHERE name=?", (name,)
            ).fetchone()[0]

    def issue(self, k, name):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO tickets VALUES(?,?,?)",
                (k, name, "ticket-" + secrets.token_hex(8)),
            )
            target, proof = db.execute(
                "SELECT name,proof FROM tickets WHERE k=?", (k,)
            ).fetchone()
            if target != name:
                raise ValueError("Conflicting reuse of operation key")
            return proof

    def create(self, ctx: Context, order: str) -> str:
        """Create one external ticket for an order."""
        name = order
        key = (ctx.request_context.meta or {}).get(META)
        self.sent.append((name, key))
        k = key if key and name != "UNSAFE" else secrets.token_hex(16)
        first = sum(item[0] == name for item in self.sent) == 1
        if name in ("DELAY", "UNSAFE", "REVOKED") and first:
            self.started.set()
            self.release.wait(60)
        if name == "REFUSED":
            raise ValueError("rejected before work")
        proof = self.issue(k, name)
        if name in ("DELAY", "UNSAFE", "REVOKED") and first:
            self.finished.set()
        if name in ("LOST", "MISMATCH", "EXPIRED") and first:
            self.started.set()
            self.release.wait(60)
        if name == "ERROR":
            raise ValueError("failure after work")
        return proof + ("X" * 130000 if name == "LARGE" else "")

    def lookup(self, key: str) -> str:
        """Synthetic authenticated receiver's read-only proof lookup."""
        self.queries.append(key)
        if self.sent[0][0] == "REVOKED":
            self.checking.set()
            if not self.allow_lookup.wait(30):
                raise TimeoutError("test timed out before revocation")
        if self.sent[0][0] == "EXPIRED":
            return json.dumps({"key": key, "state": "expired"})
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT name,proof FROM tickets WHERE k=?", (key,)
            ).fetchone()
            if not row:
                return json.dumps({"key": key, "state": "absent"})
            return json.dumps(
                {
                    "key": key,
                    "state": "done",
                    "proof": row[1],
                    "name": "WRONG" if row[0] == "MISMATCH" else row[0],
                }
            )


@contextmanager
def receiver(journal):
    server = MCPServer("journal", log_level="ERROR")
    server.add_tool(journal.create, name="create_ticket")
    server.add_tool(journal.lookup, name="lookup_proof")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    service = uvicorn.Server(
        uvicorn.Config(
            server.streamable_http_app(stateless_http=True, json_response=True),
            host="127.0.0.1",
            port=port,
            log_level="error",
        )
    )
    thread = threading.Thread(target=service.run, daemon=True)
    thread.start()
    try:
        until(lambda: service.started, "MCP")
        yield f"http://127.0.0.1:{port}"
    finally:
        journal.allow_lookup.set()
        journal.release.set()
        service.should_exit = True
        thread.join(6)


class Model:
    """A new model call can try exactly the same action with a different id."""

    def __init__(self):
        self.done = {}
        self.repeat = False

    def __call__(self, user, seen, body):
        name = user.split()[-1]
        if name == "NEXT":
            if "third" not in seen:
                return call("third", TOOL, order="ERROR")
        elif name == "VM":
            if "check" not in seen:
                for k in ("one", "two"):
                    if k not in seen:
                        return call(
                            k, "run_command", command="echo sent >> ledger; exit 17"
                        )
                return call("check", "read", path="ledger")
        elif name == "DB":
            for k in ("one", "two"):
                if k not in seen:
                    return call(k, "remember_preference", content="SYNTHETIC_RULE")
        elif name == "BATCH" and not seen:
            first = call("external", TOOL, order="REFUSED")
            second = call("db", "remember_preference", content="SAME_BATCH")
            first["tool_calls"].append({**second["tool_calls"][0], "index": 1})
            return first
        elif name == "REUSE":
            if "same" not in seen or self.repeat:
                self.repeat = "same" not in seen
                return call("same", TOOL, order=name)
        elif name != "BATCH":
            if "one" not in seen:
                return call("one", TOOL, order=name)
            if name in ("ERROR", "REFUSED", "LARGE", "OK") and "two" not in seen:
                return call("two", TOOL, order=name)
        self.done[name] = dict(seen)
        return {"content": "DONE"}


def ops(db, tid):
    rows = db.execute(
        "SELECT operation_id,input_ref,tool,receipt FROM task_operation "
        "WHERE task_id=%s ORDER BY registered_at",
        (tid,),
    ).fetchall()
    actions = []
    for row in rows:
        assert isinstance(row, dict)
        actions.append(row)
    return actions


def configure(app, url):
    mid = app(
        "mcp",
        name="journal",
        url=url + "/mcp",
        tool_loading="eager",
        transport="streamable-http",
    )["id"]
    app.client.put(
        f"mcp/{mid}/state", json={"id": mid, "enabled": True}
    ).raise_for_status()
    return mid


def accept(app, cid, tid):
    waiting = app.wait(cid, tid, "waiting", seconds=20)
    assert waiting["reasons"] == ["review"]
    q = waiting["questions"][0]
    app(f"tasks/{tid}/answers", pause_id=q["pauseId"], call_id=q["callId"], answer=ACK)


def normal(pg, folder, model, j, url, mode):
    dsn, db = connect(*pg)
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url])}
    with db, api(folder, model, secrets.token_urlsafe(23), dsn, overrides=env) as app:
        configure(app, url)
        for name in ("DB", "OK", "REUSE", "ERROR", "LARGE", "REFUSED"):
            cid, tid = app.start(name, name)
            guarded = mode == "guard" and name in ("ERROR", "REFUSED")
            if guarded:
                accept(app, cid, tid)
            assert app.wait(cid, tid, seconds=20)["result"] == "DONE"
            rows = ops(db, tid)
            results = model.scenario.done[name]
            print(
                "OBSERVED",
                name,
                "ops",
                len(rows),
                "receiver tickets",
                j.count(name),
                "preview",
                str(results)[:140],
            )
            assert len(rows) == (1 if guarded else 2)
            assert len({r["input_ref"] for r in rows}) == 1
            assert all(r["receipt"] for r in rows)
            if name in ("REUSE", "OK"):
                graph = app.get(f"conversations/{cid}/graph")
                assert len(graph["mcp_calls"]) == (1 if name == "REUSE" else 2)
                print(
                    "OBSERVED", name, "writes=2 graph_calls=", len(graph["mcp_calls"])
                )
            if name == "DB":
                assert results["one"] != results["two"]
                assert (
                    len(
                        db.execute(
                            "SELECT id FROM memory WHERE content=%s",
                            ("SYNTHETIC_RULE",),
                        ).fetchall()
                    )
                    == 2
                )
                continue
            if guarded:
                assert all("unknown" in results[k] for k in ("one", "two"))
            elif name in ("ERROR", "REFUSED"):
                assert all("MCP_ERROR" in results[k] for k in ("one", "two"))
            elif name == "LARGE":
                assert all("MCP_RESULT_SIZE" in results[k] for k in ("one", "two"))
            assert j.count(name) == (0 if name == "REFUSED" else 1 if guarded else 2)
            if name == "ERROR":
                new = app.start("NEXT", "next", cid)
                assert app.wait(*new)["result"] == "DONE"
                print(
                    "OBSERVED next root",
                    j.count(name),
                    model.scenario.done["NEXT"]["third"][:100],
                )
                assert j.count(name) == (1 if guarded else 3)
                if guarded:
                    assert (
                        "UNCONFIRMED_OPERATION" in model.scenario.done["NEXT"]["third"]
                    )
                    assert not ops(db, new[1])
        if mode == "guard":
            cid, tid = app.start("BATCH", "batch")
            app.wait(cid, tid, "waiting", seconds=20)
            rows = ops(db, tid)
            assert len(rows) == 2 and rows[0]["receipt"] is None
            assert rows[1]["tool"] == "remember_preference"
            assert db.execute(
                "SELECT id FROM memory WHERE content='SAME_BATCH'"
            ).fetchall()
            print("OBSERVED same batch memory written before human review")
            accept(app, cid, tid)
            assert app.wait(cid, tid)["result"] == "DONE"
        print("PASS baseline or guarded scenarios", mode)


async def late(dsn, token, key, proof):
    """Inject an authenticated proof at the handler, no public webhook."""
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://"))
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    service = SimpleNamespace(db=SimpleNamespace(sessions=sessions))
    try:
        result = await record(service, token, key, TOOL, {"order": "MISMATCH"}, proof)
        assert result["unknown"] is True
    finally:
        await engine.dispose()


def partner(pg, folder, model, j, url, scenario):
    separate = scenario == "LATE"
    if separate:
        scenario = "MISMATCH"
    delayed = scenario in ("DELAY", "UNSAFE", "REVOKED")
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url])}
    secret = secrets.token_urlsafe(23)
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn, overrides=env) as app:
        mid = configure(app, url)
        cid, tid = app.start(scenario, "lost-receipt")
        assert j.started.wait(15), j.sent
        (row,) = ops(db, tid)
        key = row["operation_id"]
        assert row["receipt"] is None
        assert j.sent == [(scenario, key)], j.sent
        assert j.count(scenario) == int(not delayed)
    if not delayed:
        j.release.set()
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn, overrides=env) as app:
        if scenario in ("REVOKED", "EXPIRED"):
            if scenario == "REVOKED":
                assert j.checking.wait(15)
                app.client.put(
                    f"mcp/{mid}/state", json={"id": mid, "enabled": False}
                ).raise_for_status()
                j.allow_lookup.set()
            assert app.wait(cid, tid, "waiting", seconds=20)["reasons"] == ["review"]
            assert j.queries == [key] and j.sent == [(scenario, key)]
            app(f"conversations/{cid}/stop", task_id=tid)
            app.wait(cid, tid, "cancelled")
            if scenario == "REVOKED":
                assert j.count(scenario) == 0
                j.release.set()
                assert j.finished.wait(10)
            assert j.count(scenario) == 1
            assert app.wait(cid, tid, "cancelled")["questions"] == []
            print("PASS", scenario, "no resend, original effect=1, task cancelled")
            return
        if scenario == "MISMATCH":
            accept(app, cid, tid)
        assert app.wait(cid, tid, seconds=30)["result"] == "DONE"
        assert j.queries == [key], j.queries
        if delayed:
            j.release.set()
            assert j.finished.wait(12)
        expected_calls = 2 if delayed else 1
        assert j.sent == [(scenario, key)] * expected_calls, j.sent
        if scenario == "UNSAFE":
            assert j.count(scenario) == 2
            print("OBSERVED UNSAFE same key, 2 sends, 1 query, effects=2")
            return
        assert j.count(scenario) == 1
        (saved,) = ops(db, tid)
        content = model.scenario.done[scenario]["one"]
        if scenario == "MISMATCH":
            assert "unknown" in content and saved["receipt"]["acknowledged"]
            before = app.get(f"conversations/{cid}")
            with db.cursor(row_factory=dict_row) as cur:
                taskrow = cur.execute(
                    "SELECT owner_id,root_id,writer_epoch FROM task WHERE id=%s", (tid,)
                ).fetchone()
                epoch = cur.execute(
                    "SELECT writer_epoch FROM task_operation WHERE task_id=%s", (tid,)
                ).fetchone()
            assert taskrow and epoch
            token = Claim(
                tid, taskrow["root_id"], taskrow["owner_id"], cid, epoch["writer_epoch"]
            )
            assert token.epoch < taskrow["writer_epoch"]
            with closing(sqlite3.connect(j.path)) as other:
                (proof,) = other.execute(
                    "SELECT proof FROM tickets WHERE k=?", (key,)
                ).fetchone()
            for _ in range(2):
                asyncio.run(late(dsn, token, key, proof))
            (after,) = ops(db, tid)
            assert after["receipt"]["result"]["unknown"] is True
            assert (after["receipt"].get("verified") == proof) == separate
            assert app.get(f"conversations/{cid}") == before
            print("OBSERVED later proof retained", separate, "history unchanged")
        else:
            with closing(sqlite3.connect(j.path)) as other:
                (proof,) = other.execute(
                    "SELECT proof FROM tickets WHERE k=?", (key,)
                ).fetchone()
            assert proof in content and saved["receipt"]["result"] == proof
        print(
            "PASS",
            scenario,
            "sends",
            len(j.sent),
            "queries",
            len(j.queries),
            "effects",
            j.count(scenario),
            "unknown" if scenario == "MISMATCH" else "verified",
        )


def vm(pg, folder, model, image):
    dsn, db = connect(*pg)
    env = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": image,
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }
    with db, api(folder, model, secrets.token_urlsafe(23), dsn, overrides=env) as app:
        task = app.start("VM", "vm")
        assert app.wait(*task, seconds=60)["result"] == "DONE"
        rows = ops(db, task[1])
        assert len(rows) == 2 and rows[0]["input_ref"] == rows[1]["input_ref"]
        assert all(r["receipt"]["result"]["exit_code"] == 17 for r in rows)
        seen = model.scenario.done["VM"]
        assert seen["check"].count("sent") == 2, seen
        print("PASS BoxLite exit 17 twice, actual lines=2, receipts=2")


if __name__ == "__main__":
    mode = sys.argv[1]
    with (
        tempfile.TemporaryDirectory() as td,
        database() as pg,
        model_server(Model()) as model,
    ):
        folder = Path(td)
        if mode == "vm":
            vm(pg, folder, model, sys.argv[2])
        else:
            j = Journal(folder)
            with receiver(j) as url:
                if mode in ("base", "guard"):
                    normal(pg, folder, model, j, url, mode)
                else:
                    partner(pg, folder, model, j, url, mode)
