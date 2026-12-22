"""Recover a frozen business contract and reject invalid rows outside a lookup."""

import hashlib
import json
import secrets
import tempfile
import threading
from pathlib import Path

from harness import api, batch, call, model_server
from mcp_recovery import configure, journal, journal_env, tool_names
from postgres import connect, database

from orchmesh.platform.operations import identity

REMOTE = "mcp__journal__shipment_receipt"
ORDER = "QA-742"
BAD_ORDER = "QA-743"
PRIVATE = "private-row-value"
SERIAL_PATTERN = "^SN-[0-9]{4}$"
SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "minItems": 100,
            "items": {
                "type": "object",
                "properties": {
                    "serial": {"type": "string", "pattern": SERIAL_PATTERN},
                    "inspected": {"type": "boolean"},
                },
            },
        },
    },
}
REPORT = {
    "unknown": 0,
    "error": None,
    "items": [
        {"serial": f"SN-{n:04d}", "inspected": True, "note": "封条完好"}
        for n in range(100)
    ],
}
PATH = ["items", 47, "serial"]
EXPECTED = "SN-0047"
PARAPHRASE = "SN-WRONG"


def manifest(order, attempt):
    assert attempt == 1
    if order == ORDER:
        return REPORT
    assert order == BAD_ORDER
    # Only the last row is wrong. It is well-formed JSON and does not
    # affect the field requested by the parent.
    rows = REPORT["items"]
    return {**REPORT, "items": [*rows[:-1], {**rows[-1], "inspected": PRIVATE}]}


class Delivery:
    agent = None

    def __init__(self):
        self.ready = threading.Event()
        self.release = threading.Event()
        self.ref = None
        self.original = None
        self.replied = False

    def __call__(self, user, seen, body):
        names = tool_names(body)
        if "TRIAL" in user:
            return {"content": "READY"}
        invalid = BAD_ORDER in user
        if "FETCH" in user:
            assert "result_schema" in user and SERIAL_PATTERN in user
            if "COLLISION" in user:
                # The graceful end strategy splits function batches at an
                # output tool. Even the call before that boundary must not run.
                assert REMOTE in names and "cannot_deliver" in names
                return batch(
                    call("collision", REMOTE, order="first"),
                    call("stop", "cannot_deliver", reason="unavailable"),
                    call("collision", REMOTE, order="second"),
                )
            if "receipt" not in seen:
                return call("receipt", REMOTE, order=BAD_ORDER if invalid else ORDER)
            receipt = json.loads(seen["receipt"])
            assert "deliver_result" in names and receipt["deliver"] == "deliver_result"
            assert EXPECTED not in seen["receipt"]
            if invalid:
                return call("select", "deliver_result", ref=receipt["ref"])
            if not self.ready.is_set():
                self.ref = receipt["ref"]
                self.ready.set()
                assert self.release.wait(60)
                return {"content": "discarded"}
            assert receipt["ref"] == self.ref
            # The resumed child tries to finish with prose. A structured
            # assignment must keep the original receipt through a PA retry.
            if not self.replied:
                self.replied = True
                return {"content": PARAPHRASE}
            return call("select", "deliver_result", ref=self.ref)
        assert "ROOT" in user and REMOTE not in names and "deliver_result" not in names
        assert PRIVATE not in str(body["messages"])
        if "team" not in seen:
            return call("team", "load_capability", id="collaboration")
        if "delegate" not in seen:
            return call(
                "delegate",
                "start_agent_task",
                agent_id=self.agent,
                task="FETCH COLLISION"
                if "COLLISION" in user
                else "FETCH " + (BAD_ORDER if invalid else ORDER),
                delivery="structured",
                result_schema=SCHEMA,
            )
        child = json.loads(seen["delegate"])["task_id"]
        if "COLLISION" in user:
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            assert "failed" in seen["wait"]
            return {"content": "BLOCKED"}
        if "collect" not in seen:
            # Preserve each call independently across a restart. An oversized
            # selection should give only that call a Pydantic AI retry.
            return batch(
                call("collect", "get_task_result", task_id=child, json_path=PATH),
                call("wait", "wait_for_tasks", task_ids=[child]),
                call("wide", "get_task_result", task_id=child, json_path=["items"]),
            )
        status = "failed" if invalid else "succeeded"
        assert status in seen["wait"] and EXPECTED not in seen["wait"]
        assert "result_schema" not in seen["wait"]
        assert PARAPHRASE not in seen["wait"]
        page = json.loads(seen["collect"])
        assert page["delivery"] == "structured"
        assert PARAPHRASE not in seen["collect"]
        if invalid:
            assert page["status"] == "failed" and page["result"] is None
            assert not page["artifacts"] and "original" not in page
            assert "结构化" in page["error"] and "items[99].inspected" in page["error"]
            assert EXPECTED not in seen["collect"]
            return {"content": "REJECTED"}
        assert "字段过大" in seen["wide"] and "SN-0048" not in seen["wide"]
        assert page["found"] and page["json_path"] == PATH
        assert page["result"] == EXPECTED and "SN-0048" not in seen["collect"]
        self.original = page["original"]
        return {"content": page["result"]}


def run(data, pg, model, remote):
    url, effects, _, _ = remote
    env = journal_env(url)
    password = secrets.token_urlsafe(24)
    dsn, db = connect(*pg)
    with db, api(data, model, password, dsn, overrides=env) as app:
        dest = configure(app, url, "eager")
        app.client.put(
            f"mcp/{dest}/state", json={"id": dest, "enabled": False}
        ).raise_for_status()
        draft = app(
            "agents",
            name="Structured delivery",
            instructions="Return an original report.",
            tools=[],
            mcps=[{"id": dest}],
        )
        agent = draft["id"]
        model.scenario.agent = agent
        trial = app.start_trial(draft)
        assert app.wait(*trial)["result"] == "READY"
        app.publish(agent, trial[1])
        cid, root = app.start("ROOT", "delivery")
        app.wait(cid, root, "waiting")
        assert model.scenario.ready.wait(30)
        (child,) = [t for t in app.tasks(cid) if t["parent_id"] == root]
        assert not child["artifacts"] and effects == [ORDER]
        pending = db.execute(
            """SELECT call_id FROM pending_action
               WHERE task_id=%s AND resolved_at IS NULL""",
            (root,),
        ).fetchall()
        assert {r["call_id"] for r in pending} == {"collect", "wait", "wide"}
        saved = "SELECT operation_id, receipt FROM task_operation WHERE task_id=%s"
        contract = "SELECT request_body FROM task_input WHERE task_id=%s"
        collection = "SELECT collected_at FROM delegation WHERE target_id=%s"
        (request,) = db.execute(contract, (child["id"],)).fetchall()
        assert request["request_body"]["delivery"] == "structured"
        frozen = request["request_body"]["result_schema"]
        records = frozen["properties"]["items"]
        assert records["minItems"] == 100
        fields = records["items"]["properties"]
        assert fields["serial"]["pattern"] == SERIAL_PATTERN
        assert fields["inspected"]["type"] == "boolean"
        (before,) = db.execute(saved, (child["id"],)).fetchall()
        assert before["receipt"]["result"] == {"mcp_result": REPORT}
        assert before["operation_id"][:24] == model.scenario.ref

    # harness.api terminates the old worker while its model request is pending.
    model.scenario.release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, password, dsn, overrides=env) as app:
        assert app.wait(cid, root)["result"] == EXPECTED
        (file,) = app.wait(cid, child["id"])["artifacts"]
        response = app.client.get("workspace/file", params={"path": file["path"]})
        response.raise_for_status()
        original = model.scenario.original
        assert original["schema_digest"] == identity(frozen)
        assert file["id"] == original["id"] and file["name"] == "result.json"
        assert hashlib.sha256(response.content).hexdigest() == original["digest"]
        assert json.dumps(response.json(), sort_keys=True) == json.dumps(
            REPORT, sort_keys=True
        )
        assert db.execute(saved, (child["id"],)).fetchall() == [before]
        assert db.execute(contract, (child["id"],)).fetchall() == [request]
        (collected,) = db.execute(collection, (child["id"],)).fetchall()
        assert collected["collected_at"] is not None
        assert effects == [ORDER] and len(app.tasks(cid)) == 2
        for action in ("receipt", PARAPHRASE, "select", "collect"):
            assert model.actions.count(action) == 1
        print(
            "PASS recovered schema and receipt, rejected prose, one dispatch and lookup"
        )

        start = len(model.actions)
        cid, root = app.start("ROOT " + BAD_ORDER, "invalid-ledger")
        assert app.wait(cid, root)["result"] == "REJECTED"
        (child,) = [t for t in app.tasks(cid) if t["parent_id"] == root]
        assert child["status"] == "failed" and not child["artifacts"]
        assert not child["result"] and PRIVATE not in child["error"]
        (failed,) = db.execute(saved, (child["id"],)).fetchall()
        assert failed["receipt"]["result"] == {"mcp_result": manifest(BAD_ORDER, 1)}
        assert not db.execute(
            "SELECT 1 FROM artifact WHERE task_id=%s", (child["id"],)
        ).fetchall()
        assert db.execute(collection, (child["id"],)).fetchall() == [
            {"collected_at": None}
        ]
        assert effects == [ORDER, BAD_ORDER]
        for action in ("receipt", "select", "collect"):
            assert model.actions[start:].count(action) == 1
        print(
            "PASS invalid last row rejected without publication, collection or resend"
        )

        cid, root = app.start("ROOT COLLISION", "ambiguous-batch")
        assert app.wait(cid, root)["result"] == "BLOCKED"
        (child,) = [t for t in app.tasks(cid) if t["parent_id"] == root]
        assert child["status"] == "failed" and not child["artifacts"]
        assert model.actions.count("collision") == 1
        assert not db.execute(saved, (child["id"],)).fetchall()
        assert effects == [ORDER, BAD_ORDER]
        print("PASS duplicate call ID across an output boundary, zero writes")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Delivery()) as model,
        journal(0, structured=True, manifest=manifest) as remote,
    ):
        run(Path(folder), pg, model, remote)
