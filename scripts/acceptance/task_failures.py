"""Inject task SQL failures, deadlines and concurrency into the real service."""

import secrets
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, until


def scenario(data, pg):
    gate = threading.Event()
    inflight = threading.Event()
    release = threading.Event()

    def respond(user, seen, body):
        if "KILL_MODEL" in user:
            inflight.set()
            release.wait(25)
            return {"content": "lost-inflight"}
        if "TIME_LIMIT" in user:
            gate.wait(20)
            return {"content": "late"}
        if "EXPIRE" in user:
            return call(
                "timeout",
                "ask_user_question",
                questions=[
                    {
                        "header": "region",
                        "question": "Where?",
                        "options": [{"label": "A"}, {"label": "B"}],
                    }
                ],
            )
        if "PUBLISH_DENIED" in user:
            return {"content": "ROLLBACK_MARKER"}
        assert "ROLLBACK_MARKER" not in str(body)
        return {"content": "complete"}

    admin = secrets.token_urlsafe(20)
    dsn, db = connect(*pg)
    with db, model_server(respond) as model:
        settings = {
            "ORCHMESH_RUN_TIMEOUT": "3",
            "ORCHMESH_QUESTION_TIMEOUT": "3",
            "ORCHMESH_MAX_ACTIVE_RUNS": "1",
        }
        with api(data, model, admin, dsn, overrides=settings) as app:
            db.execute("""
                CREATE FUNCTION abort_publish() RETURNS trigger AS $$
                BEGIN
                    IF NEW.request_key='block' AND NEW.outcome='succeeded' THEN
                        RAISE EXCEPTION 'Synthetic publish denial';
                    END IF;
                    IF NEW.request_key='publish-wait' AND NEW.outcome='succeeded' THEN
                        PERFORM pg_advisory_xact_lock(707141);
                    END IF;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql
            """)
            db.execute("""
                CREATE TRIGGER publication BEFORE UPDATE ON task
                FOR EACH ROW EXECUTE FUNCTION abort_publish()
            """)
            db.execute("SELECT pg_advisory_lock(707141)")
            try:
                chat, publishing = app.start("PUBLISH_DELAY", "publish-wait")
                until(
                    lambda: db.execute("""
                        SELECT 1 FROM pg_locks WHERE locktype='advisory'
                            AND objid=707141 AND NOT granted
                    """).fetchone(),
                    "publish blocked before commit",
                    seconds=15,
                )
                snapshot = app.get(f"conversations/{chat}")
                assert (
                    snapshot["task_id"] == publishing
                    and snapshot["status"] == "running"
                )
                assert not app.tasks(chat)[0]["result"]
                node = app.get(f"conversations/{chat}/graph")["calls"][0]
                assert node["activity"] == "saving" and not node["worker_attached"]
                assert app.get("admin/overview")["attached_workers"] == 0
                preview = snapshot["messages"][-1]
                assert preview["role"] == "assistant" and preview["status"] == "running"
                assert preview["content"][0]["text"] == "complete"
            finally:
                db.execute("SELECT pg_advisory_unlock(707141)")
            assert app.wait(chat, publishing)["result"] == "complete"
            _, final = app.get(f"conversations/{chat}")["messages"]
            assert final["id"] == preview["id"] and final["status"] == "succeeded"
            print("PASS preview remains visible until the result commits", flush=True)

            cid, tid = app.start("PUBLISH_DENIED", "block")
            failed = app.wait(cid, tid, "failed", seconds=15)
            assert failed["error"] and not failed["result"]
            assert not app.get(f"tasks/{tid}/effective-prompt")["available"]
            assert "ROLLBACK_MARKER" not in str(app.get(f"tasks/{tid}"))
            _, next_id = app.start("NEXT", "after", cid)
            assert app.wait(cid, next_id)["result"] == "complete"
            assert model.actions.count("ROLLBACK_MARKER") == 1
            print(
                "PASS rejected final SQL rolled back history, next turn available",
                flush=True,
            )

            # Deliberately remove the reference in this isolated test database.
            db.execute(
                """UPDATE task SET resolution=jsonb_set(resolution,
                    '{source_session}',to_jsonb('missing'::text)) WHERE id=%s""",
                (next_id,),
            )
            before = len(model.requests)
            _, missing = app.start("BRANCH_LOST", "missing", cid)
            assert app.wait(cid, missing, "failed", seconds=15)["error"]
            assert len(model.requests) == before
            print("PASS unavailable parent failed before any model call", flush=True)

            cid = app("conversations")["id"]

            def submit(_):
                return app.start("ONCE", "race", cid)[1]

            with ThreadPoolExecutor(max_workers=8) as pool:
                ids = list(pool.map(submit, range(8)))
            assert len(set(ids)) == 1 and len(app.tasks(cid)) == 1
            app.wait(cid, ids[0])
            assert len(model.requests) == before + 1
            print(
                "PASS 8 concurrent HTTP admissions, one Task and one model request",
                flush=True,
            )

            try:
                cid, delayed = app.start("TIME_LIMIT", "delayed")
                deadline = app.wait(cid, delayed, "failed", seconds=12)
                assert "超时" in deadline["error"], deadline
            finally:
                gate.set()
            _, fresh = app.start("FRESH", "fresh", cid)
            app.wait(cid, fresh)
            print(
                "PASS model deadline releases capacity and rejects late output",
                flush=True,
            )

            cid, question = app.start("EXPIRE", "expiring")
            item = app.wait(cid, question, "waiting")["actions"][0]
            interrupted_cid, interrupted = app.start("KILL_MODEL", "interrupt-request")
            assert inflight.wait(12)
            issued = len(model.requests)
            at = db.execute("SELECT clock_timestamp() AS stamp").fetchone()["stamp"]
        release.set()
        until(
            lambda: db.execute(
                "SELECT clock_timestamp() > %s+interval '3.2 seconds' AS elapsed", (at,)
            ).fetchone()["elapsed"],
            "expired interrupted task",
        )
        with api(data, model, admin, dsn, overrides=settings) as app:
            assert (
                "超时"
                in app.wait(interrupted_cid, interrupted, "failed", seconds=15)["error"]
            )
            assert len(model.requests) == issued
            print(
                "PASS crash during model call, deadline elapsed, no resend", flush=True
            )
            assert app.wait(cid, question, "expired", seconds=15)["error"]
            assert (
                app.client.post(
                    f"tasks/{question}/answers",
                    json={
                        "pause_id": item["pause_id"],
                        "call_id": item["call_id"],
                        "answer": {
                            "kind": "question",
                            "answers": [{"id": "region", "selected": ["A"]}],
                        },
                    },
                ).status_code
                == 409
            )
            _, fresh = app.start("FRESH", "after-expiry", cid)
            app.wait(cid, fresh)
            assert model.actions.count("timeout") == 1

            def all_closed():
                return not db.execute("""SELECT t.id FROM task t
                    LEFT JOIN dbos.workflow_status w ON w.workflow_uuid=t.id
                    WHERE t.outcome IS NULL OR w.status IS DISTINCT FROM 'SUCCESS'
                    """).fetchall()

            until(all_closed, "workflow completion", seconds=12)
            print(
                "PASS deadline survived worker restart, no stranded tasks", flush=True
            )


if __name__ == "__main__":
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        scenario(Path(folder), pg)
