"""Compare Task and DBOS outcomes with and without a per-turn workflow.

Run from the repository root. Only the isolated copy is changed. Requires
the local acceptance dependencies, Docker and postgres:16.10.
"""

import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from harness import api, call, model_server
from postgres import connect, database, until


def respond(user, results, body):
    if "city" in results:
        return {"content": "answered"}
    return call(
        "city",
        "ask_user_question",
        questions=[
            {
                "header": "city",
                "question": "Where?",
                "options": [{"label": "A"}, {"label": "B"}],
            }
        ],
    )


def answer(app, tid, question):
    app(
        f"tasks/{tid}/answers",
        pause_id=question["pauseId"],
        call_id=question["callId"],
        answer={"answers": [{"id": "city", "selected": ["A"]}]},
    )


def snapshot(db, tid, phase):
    rows = db.execute(
        """SELECT name, status, recovery_attempts AS tries
           FROM dbos.workflow_status
           WHERE workflow_uuid=%s OR parent_workflow_id=%s
           ORDER BY created_at, workflow_uuid""",
        (tid, tid),
    ).fetchall()
    print(phase, rows, flush=True)
    return rows


def main(path, pg, *, inline=False, budget=4, timeout=4):
    tree = path / "copy"
    src = Path("apps/server/src")
    shutil.copytree(
        Path.cwd() / src, tree / src, ignore=shutil.ignore_patterns("__pycache__")
    )
    if inline:
        code = tree / src / "orchmesh/platform/durable.py"
        old = "@DBOS.workflow()\nasync def run_agent_turn("
        assert code.read_text().count(old) == 1
        code.write_text(code.read_text().replace(old, "async def run_agent_turn("))
    data = path / "data"
    data.mkdir()
    settings = {
        "ORCHMESH_RUN_TIMEOUT": str(timeout),
        "ORCHMESH_QUESTION_TIMEOUT": "180",
        "ORCHMESH_TASK_REQUEST_LIMIT": str(budget),
    }
    print("START", "inline", inline, "budget", budget, "timeout", timeout, flush=True)
    dsn, db = connect(*pg)
    password = secrets.token_urlsafe(20)
    with db, model_server(respond) as model:

        def app_instance():
            return api(data, model, password, dsn, checkout=tree, overrides=settings)

        with app_instance() as app:
            cid, tid = app.start("Please ask", "probe")
            q = app.wait(cid, tid, "waiting")["questions"][0]
            view = app.get(f"conversations/{cid}")
            assert view["run_id"] == tid and view["status"] == "running"
            rows = snapshot(db, tid, "waiting")
            assert rows[0]["status"] == "PENDING"
            assert len(rows) == (1 if inline else 2)
            if not inline:
                assert rows[1]["status"] == "SUCCESS"
        # The fixture kills the process on context exit. Only a 4s run
        # deadline expires here. All questions remain valid.
        time.sleep(5)
        with app_instance() as app:

            def parent():
                return db.execute(
                    """SELECT status, recovery_attempts AS tries
                       FROM dbos.workflow_status WHERE workflow_uuid=%s""",
                    (tid,),
                ).fetchone()

            until(lambda: parent()["tries"] >= 2, "parent replay")
            task = app.tasks(cid)[0]
            assert task["status"] == "waiting"
            assert task["questions"][0] == q
            answer(app, tid, q)
            until(
                lambda: parent()["status"] not in ("PENDING", "ENQUEUED"),
                "parent completion",
                15,
            )
            task = app.tasks(cid)[0]
            rows = snapshot(db, tid, task["status"])
            print("RESULT", task["result"], task["error"], model.actions, flush=True)
            if inline and timeout == 4:
                # Expected negative control on the pinned version. Inspect the
                # DBOS log for RunTimedOut followed by DBOSUnexpectedStepError.
                assert parent()["status"] == "ERROR"
                assert task["status"] == "waiting" and model.actions == ["city"]
                print("REPRODUCED expired inline replay failure")
                return
            assert parent()["status"] == "SUCCESS"
            assert len(rows) == (1 if inline else 3)
            assert all(r["status"] == "SUCCESS" for r in rows)
            if budget == 1:
                assert task["status"] == "failed"
                assert "模型调用次数上限" in task["error"]
                assert model.actions == ["city"]
            else:
                assert task["status"] == "succeeded"
                assert task["result"] == "answered"
                assert model.actions == ["city", "answered"]


if __name__ == "__main__":
    for inline, budget, timeout in [
        (False, 4, 4),
        (False, 1, 4),
        (True, 4, 120),
        (True, 4, 4),
    ]:
        with tempfile.TemporaryDirectory() as folder, database() as pg:
            main(Path(folder), pg, inline=inline, budget=budget, timeout=timeout)
