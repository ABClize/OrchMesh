"""Measure one task with repeated pauses over real API, DBOS and PostgreSQL."""

import hashlib
import json
import secrets
import tempfile
from pathlib import Path

from human_service import (
    answer,
    api,
    ask,
    connect,
    database,
    docker,
    items,
    model_server,
    pending,
    submit,
    together,
    until,
)

BATCHES = [("city", "port"), *((f"route{i}",) for i in range(1, 7))]
IDS = {key for batch in BATCHES for key in batch}


def scenario(user, seen, body):
    if "CONTINUE" in user:
        return {"content": "INHERITED" if set(seen) == IDS else "MISSING"}
    for batch in BATCHES:
        if not set(batch).issubset(seen):
            return together(*(ask(key) for key in batch))
    return {"content": "DONE"}


def report(db):
    rows = db.execute("""
        SELECT function_name, count(*) AS n, sum(octet_length(output)) AS total,
               min(octet_length(output)) AS smallest,
               max(octet_length(output)) AS largest
          FROM dbos.operation_outputs
         WHERE function_name IN ('read_turn', 'DBOS.getResult')
         GROUP BY function_name ORDER BY function_name
    """).fetchall()
    assert len(rows) == 2, rows
    for row in rows:
        assert row["n"] == len(BATCHES) + 1, row
        print(
            row["function_name"],
            row["n"],
            int(row["total"]),
            row["smallest"],
            row["largest"],
        )
    print(
        db.execute("""
        SELECT count(*) FILTER (WHERE payload ? 'state') AS with_state,
               sum(octet_length(payload::text)) AS payload_bytes
          FROM pending_action
    """).fetchone()
    )


def main():
    secret = secrets.token_urlsafe(24)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(scenario) as model,
    ):
        dsn, db = connect(*pg)
        data = Path(folder)
        with db, api(data, model, secret, dsn) as app:
            cid, tid = app.start("ROUTES", "routes")
            first = items(app, cid, tid)
            assert set(first) == {"city", "port"}
            assert submit(app, tid, first["city"], answer("city")) == 200
            assert pending(db, tid) == {"city": True, "port": False}
            assert len(vars(model)["requests"]) == 1
        docker("kill", pg[0])
        docker("start", pg[0])
        dsn, db = connect(*pg)
        with db, api(data, model, secret, dsn) as app:
            assert items(app, cid, tid) == {"port": first["port"]}
            assert submit(app, tid, first["city"], answer("city")) == 200
            assert submit(app, tid, first["city"], answer("city", "West")) == 409
            assert submit(app, tid, first["port"], answer("port", "West")) == 200
            for (key,) in BATCHES[1:]:
                # The HTTP answer commits before the workflow advances the pause.
                batch = until(lambda: items(app, cid, tid), f"waiting for {key}")
                assert set(batch) == {key}
                assert submit(app, tid, batch[key], answer(key)) == 200
            assert app.wait(cid, tid)["result"] == "DONE"
            assert vars(model)["actions"] == [batch[0] for batch in BATCHES] + ["DONE"]
            report(db)
            assert (
                app.wait(*app.start("CONTINUE", "next", cid))["result"] == "INHERITED"
            )
            messages = vars(model)["requests"][-1]["messages"]
            tools = json.dumps(
                [r["tools"] for r in vars(model)["requests"]], sort_keys=True
            )
            print("schemas", hashlib.sha256(tools.encode()).hexdigest())
            answers = [m for m in messages if m["role"] == "tool"]
            assert len(answers) == len(IDS)
            assert all(
                ("West" if m["tool_call_id"] == "port" else "East") in m["content"]
                for m in answers
            )
            assert [m["content"] for m in messages if m["role"] == "user"] == [
                "ROUTES",
                "CONTINUE",
            ]
            print("PASS 7 pauses, 8 answers, API + PostgreSQL kill, 1 inherited branch")


if __name__ == "__main__":
    main()
