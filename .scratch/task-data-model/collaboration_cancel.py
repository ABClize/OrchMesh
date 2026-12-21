"""Stop the creator of shared work after an MCP dispatch without a receipt.

Run from the repository root. No provider, user database, or host commands
in the agent. All services are fixtures, including a disposable PostgreSQL.
"""

import json
import secrets
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from collaboration import batch
from harness import api, call, model_server
from mcp_recovery import configure, journal
from postgres import connect, database, until


class SharedWork:
    agent = None
    observed = None

    def delegate(self, key, text):
        return call(
            key, "start_agent_task", agent_id=self.agent, task=text, work_key=key
        )

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if user == "ROOT":
            if "a" not in seen:
                return batch(self.delegate("a", "A"), self.delegate("b", "B"))
            if "both" not in seen:
                ids = [json.loads(seen[k])["task_id"] for k in ("a", "b")]
                return call("both", "wait_for_tasks", task_ids=ids)
            return {"content": "ROOT_DONE"}
        if user in ("A", "B"):
            if "shared" not in seen:
                return self.delegate("shared", "C")
            target = json.loads(seen["shared"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[target])
            if "read" not in seen:
                return call("read", "get_task_result", task_id=target)
            self.observed = json.loads(seen["read"])
            if "again" not in seen:
                return self.delegate("again", "C")
            assert "未能核实" in seen["again"], seen["again"]
            return {"content": "RETRY_BLOCKED"}
        assert user == "C", user
        if "search" not in seen:
            return call("search", "search_tools", queries=["签收凭证"])
        if "ship" not in seen:
            return call("ship", "mcp__journal__shipment_receipt", order="hold")
        raise AssertionError("A cancelled worker must not resume the model")


def run(data, pg, model, url, effects, release, marker):
    admin = secrets.token_urlsafe(20)
    settings = {
        "ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]]),
        "ORCHMESH_MAX_ACTIVE_RUNS": "3",
    }
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=settings) as app:
        dest = configure(app, url, "on-demand")
        agent = app(
            "agents",
            name="Shared work probe",
            instructions="Complete the assigned work.",
            tools=["collaboration"],
            mcps=[{"id": dest}],
        )["id"]
        model.scenario.agent = agent
        assert app.wait(*app.start("TRIAL", "trial", agent_id="draft:" + agent))
        app(f"agents/{agent}/publish", confirm=True)
        cid, root = app.start("ROOT", "root")

        def dispatched():
            rows = app.tasks(cid)
            return (
                effects == ["hold"]
                and len(rows) == 4
                and sum(t["status"] == "waiting" for t in rows) == 3
            )

        until(dispatched, "shared MCP dispatched, both callers waiting", 20)
        assert (
            db.execute(
                "SELECT count(*) AS n FROM task_operation WHERE receipt IS NULL"
            ).fetchone()["n"]
            == 1
        )

    # The harness killed the worker, so no response can reach that process.
    release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=settings) as app:

        def ready():
            rows = app.tasks(cid)
            if len(rows) == 4 and all(t["status"] == "waiting" for t in rows):
                return next((t for t in rows if t["reasons"] == ["review"]), None)

        shared = until(ready, "review after worker takeover")
        tid, creator = shared["id"], shared["parent_id"]
        links = db.execute(
            """SELECT caller_id, reused FROM delegation
               WHERE target_id=%s ORDER BY reused""",
            (tid,),
        ).fetchall()
        assert len(links) == 2 and links[0] == {"caller_id": creator, "reused": False}
        assert links[1]["reused"]
        consumer = links[1]["caller_id"]
        assert (
            app(f"conversations/{cid}/stop", task_id=creator)["status"] == "cancelling"
        )
        app.wait(cid, tid, "cancelled")
        app.wait(cid, creator, "cancelled")
        assert app.wait(cid, consumer)["result"] == "RETRY_BLOCKED"
        assert app.wait(cid, root)["result"] == "ROOT_DONE"
        read = model.scenario.observed
        assert read["status"] == "cancelled"
        assert marker not in str(read) and effects == ["hold"]
        assert len(app.tasks(cid)) == 4
        row = db.execute(
            """SELECT op.receipt IS NULL AS unknown, p.resolution->>'closed' AS closed
               FROM task_operation op JOIN pending_action p ON p.task_id=op.task_id
               WHERE op.task_id=%s AND p.kind='review'""",
            (tid,),
        ).fetchone()
        assert row == {"unknown": True, "closed": "cancelled"}, row
        print("PASS creator and shared child cancelled, other caller and root finished")
        print("MCP dispatches", len(effects), "review", row, "same request blocked")
        print("Consumer read", {k: read[k] for k in ("status", "error", "artifacts")})


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(SharedWork()) as model,
        journal() as remote,
    ):
        run(Path(folder), pg, model, *remote)
