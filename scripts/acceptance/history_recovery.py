"""Fork at a past turn and stop during a question, using only authenticated HTTP."""

import json
import secrets
import tempfile
from pathlib import Path

from harness import api, call, chat_calls, model_server
from postgres import connect, database


def respond(user, results, body):
    if "WINDOW_" in user:
        return {"content": "limited prefix"}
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
    cid = app("conversations")["id"]
    path = f"conversations/{cid}"
    with app.chat_events(cid) as frames:
        (idle,) = frames
    assert idle == {"type": "snapshot", **app.get(path)}
    assert idle["status"] == "idle" and idle["task_id"] is None
    quote = "原始引用\n> 保留格式"
    one = app(f"{path}/runs", text="first", quote=quote, request_id="1")["id"]
    assert app.wait(cid, one)["result"] == "one"
    _, two = app.start("second", "2", cid)
    assert app.wait(cid, two)["result"] == "two"
    original = app.get(path)
    prefix = original["messages"]
    assert [m["task_id"] for m in prefix] == [one, one, two, two]
    assert prefix[0]["content"] == "first" and prefix[0]["quote"] == quote
    assert prefix[0]["request_id"] == "1" and prefix[2]["request_id"] == "2"
    assert len({m["id"] for m in prefix}) == 4
    fork = app(f"{path}/fork", source_task_id=one)["id"]
    _, other = app.start("branch", "3", fork)
    assert app.wait(fork, other)["result"] == "separate"
    assert app.get(path) == original
    branch = app.get(f"conversations/{fork}")["messages"]
    assert [m.get("task_id") for m in branch] == [None, None, other, other]
    assert branch[0]["quote"] == quote and branch[0].get("request_id") is None
    _, tid = app.start("interrupt", "4", cid)
    app.wait(cid, tid, "waiting")
    waiting = app.get(path)
    assert waiting["status"] == "waiting" and waiting["task_id"] == tid
    (q,) = waiting["pending_actions"]
    (call,) = chat_calls(waiting["messages"])
    assert q["task_id"] == tid and q["actions"][0]["call_id"] == call["toolCallId"]
    assert call["toolCallId"] == "question" and call.get("result") is None
    assert waiting["messages"][:4] == prefix
    assert waiting["messages"][-1]["status"] == "waiting"

    # A reconnect starts from the full persisted conversation. After a stop,
    # the stream must end with just the cancelled task and no stale actions.
    with app.chat_events(cid) as frames:
        assert next(frames) == {"type": "snapshot", **waiting}
        assert app(f"{path}/stop", task_id=tid)["status"] == "cancelling"
        updates = list(frames)
    for frame in updates:
        assert frame["type"] == "task" and frame["task_id"] == tid
        assert frame["messages"] and all(m["task_id"] == tid for m in frame["messages"])
    assert updates and updates[-1]["status"] == "cancelled"
    assert updates[-1]["messages"][-1]["status"] == "cancelled"
    assert not updates[-1]["pending_actions"]
    app.wait(cid, tid, "cancelled")
    assert app.get(path)["messages"] == prefix + updates[-1]["messages"]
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
    print("PASS scoped history, middle fork, stop and session projections")


def request_budget(app, model):
    # One allowed step per task. Prior successful turns didn't consume the
    # next task's step, but an answer to this task must not replenish it.
    count = len(model.requests)
    cid, tid = app.start("interrupt budget", "limited")
    question = app.wait(cid, tid, "waiting")["actions"][0]
    app(
        f"tasks/{tid}/answers",
        pause_id=question["pause_id"],
        call_id=question["call_id"],
        answer={"kind": "question", "answers": [{"id": "city", "selected": ["A"]}]},
    )
    result = app.wait(cid, tid, "failed")
    assert "模型调用次数上限" in result["error"]
    assert len(model.requests) == count + 1
    print("PASS per-task model request limit resets only across tasks")


def context_limit(app, model):
    cid = None
    for index in range(5):
        text = f"WINDOW_{index} " + ("a brief history. " * 1000)
        cid, tid = app.start(text, "context-" + str(index), cid)
        app.wait(cid, tid)
    sent = [
        item["content"]
        for item in model.requests[-1]["messages"]
        if item["role"] == "user"
    ]
    assert 1 <= len(sent) < 5 and sent[-1].startswith("WINDOW_4")
    messages = app.get(f"conversations/{cid}")["messages"]
    assert len(messages) == 10 and messages[0]["content"].startswith("WINDOW_0")
    prompt = app.get(f"tasks/{tid}/effective-prompt")["snapshot"]["input"]
    shown = [
        item["content"][0]["text"]
        for item in prompt["messages"]
        if item["role"] == "user"
    ]
    assert shown == sent and prompt["omitted_messages"] == 2 * (5 - len(sent))
    count = len(model.requests)
    _, too_big = app.start("WINDOW_TOO_LARGE " + "字" * 30000, "overflow", cid)
    item = app.wait(cid, too_big, "failed")
    assert "上下文窗口" in item["error"] and len(model.requests) == count
    print("PASS request and inspector agree, full transcript retained")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        dsn, db = connect(*pg)
        with (
            db,
            api(
                Path(folder),
                model,
                secrets.token_urlsafe(20),
                dsn,
                overrides={
                    "ORCHMESH_TASK_REQUEST_LIMIT": "1",
                    "ORCHMESH_MODELS": json.dumps(
                        [
                            {
                                "id": "local-model",
                                "key": "default",
                                "name": "Local",
                                "api_key": "local-only",
                                "base_url": f"http://127.0.0.1:{model.server_port}/v1",
                                "context_window": 16384,
                            }
                        ]
                    ),
                },
            ) as app,
        ):
            scenario(app)
            request_budget(app, model)
            context_limit(app, model)
