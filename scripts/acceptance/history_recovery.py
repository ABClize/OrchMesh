"""Fork at a past turn and stop during a question, using only authenticated HTTP."""

import secrets
import tempfile
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database


def respond(user, results, body):
    if "fresh_after_cancel" in user:
        assert "interrupt" not in user
        return {"content": "clean"}
    if "interrupt" in user:
        return call(
            "question",
            "ask_user_question",
            questions=[
                {
                    "header": "city",
                    "question": "Where?",
                    "options": [{"label": "A"}, {"label": "B"}],
                }
            ],
        )
    if "branch" in user:
        assert "first" in user and "second" not in user
        return {"content": "separate"}
    if "second" in user:
        assert "first" in user
        return {"content": "two"}
    assert "first" in user
    return {"content": "one"}


def scenario(app):
    cid, one = app.start("first", "1")
    assert app.wait(cid, one)["result"] == "one"
    _, two = app.start("second", "2", cid)
    assert app.wait(cid, two)["result"] == "two"
    path = f"conversations/{cid}"
    original = app.get(path)
    assert len(original["messages"]) == 4, original
    assert [m["task_id"] for m in original["messages"]] == [one, one, two, two]
    fork = app(f"{path}/fork", source_task_id=one)["id"]
    _, other = app.start("branch", "3", fork)
    assert app.wait(fork, other)["result"] == "separate"
    assert app.get(path) == original
    assert len(app.get(f"conversations/{fork}")["messages"]) == 4
    _, tid = app.start("interrupt", "4", cid)
    app.wait(cid, tid, "waiting")
    q = app.get(path)["pending_questions"][0]
    assert q["questions"][0]["callId"] == "question"
    assert app(f"{path}/stop", task_id=tid)["status"] == "cancelling"
    app.wait(cid, tid, "cancelled")
    _, new = app.start("fresh_after_cancel", "5", cid)
    assert app(f"{path}/stop", task_id=tid)["status"] == "cancelled"
    assert app.wait(cid, new)["result"] == "clean"
    assert app.get("admin/overview")["statuses"] == {"succeeded": 4, "cancelled": 1}
    assert app.get("admin/tasks?search=fresh_after_cancel")["total"] == 1
    assert app.get("admin/task-sessions")["total"] == 2
    assert app.get(f"tasks/{one}")["messages"][-1]["content"][0]["text"] == "one"
    assert len(app.get(f"tasks/{one}/session-history")["tasks"]) == 4
    assert app.get(f"tasks/{two}/history")["log_available"]
    assert len(app.get(f"{path}/graph")["calls"]) == 4
    assert app.get(f"tasks/{one}/effective-prompt")["available"]
    print(
        "PASS scoped history, middle fork, interruption, stop, session and task projections"
    )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        dsn, db = connect(*pg)
        with db, api(Path(folder), model, secrets.token_urlsafe(20), dsn) as app:
            scenario(app)
