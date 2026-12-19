"""Measure persisted replay payloads with a short, fixed 52-task conversation."""

import secrets
import tempfile
from pathlib import Path

from harness import api, model_server
from postgres import connect, database


def respond(user, results, body):
    prompt = [m["content"] for m in body["messages"] if m["role"] == "user"][-1]
    return {"content": "Response " + prompt}


def measure(app, db, model):
    cid = None
    prompts = [f"request-{i}" for i in range(1, 53)]
    for number, prompt in enumerate(prompts, start=1):
        cid, tid = app.start(prompt, str(number), cid)
        assert app.wait(cid, tid)["result"] == "Response " + prompt
    snapshot = app.get(f"conversations/{cid}")
    assert len(model.requests) == len(prompts)
    assert len(snapshot["messages"]) == 2 * len(prompts)
    assert [
        m["content"] for m in model.requests[-1]["messages"] if m["role"] == "user"
    ] == prompts
    # Test-only diagnostics, no application reads or writes DBOS internals.
    size = db.execute("""
        SELECT sum(pg_total_relation_size(oid)) AS bytes
        FROM pg_class WHERE relnamespace = 'dbos'::regnamespace AND relkind = 'r'
    """).fetchone()["bytes"]
    print(f"DBOS tables with indexes and TOAST: {int(size)} bytes")
    rows = db.execute("""
        SELECT function_name, count(*) AS n, sum(length(output)) AS total,
               max(length(output)) AS largest, min(length(output)) AS smallest
          FROM dbos.operation_outputs
         WHERE function_name IN ('read_turn', 'DBOS.getResult') GROUP BY function_name
    """).fetchall()
    assert len(rows) == 2
    for row in rows:
        assert row["n"] == len(prompts)
        name = row["function_name"]
        print(name, "total", row["total"], "largest", row["largest"])
        # The result carries only one task, even on the 52nd turn. The input
        # includes the whole visible prefix, compressed for deterministic replay.
        if name == "DBOS.getResult":
            assert row["largest"] < row["smallest"] * 2
        else:
            assert row["largest"] < 100_000
    print("PASS 52 tasks, 104 messages, bounded replay payloads")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        dsn, db = connect(*pg)
        with db, api(Path(folder), model, secrets.token_urlsafe(23), dsn) as app:
            measure(app, db, model)
