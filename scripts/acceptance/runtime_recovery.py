"""Exercise partial answers across takeover and DBOS ownership across lifespans."""

import asyncio
import os
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from harness import api, batch, call, chat_calls, model_server, service_env
from postgres import connect, database, docker, until

BATCHES = [("city", "port"), *((f"route{i}",) for i in range(1, 7))]


def ask(key):
    return call(
        key,
        "ask_user_question",
        questions=[
            {
                "header": key,
                "question": f"Select {key}?",
                "options": [{"label": "East"}, {"label": "West"}],
            }
        ],
    )


def respond(user, seen, body):
    if user == "AFTER":
        if "resume" not in seen:
            return ask("resume")
        assert "East" in seen["resume"]
        return {"content": "ANSWERED"}
    if user != "ROUTES":
        return {"content": user}
    for group in BATCHES:
        if not set(group).issubset(seen):
            return batch(*(ask(key) for key in group))
    return {"content": "DONE"}


def answer(question, value):
    key = question["call_id"]
    return {
        "pause_id": question["pause_id"],
        "call_id": key,
        "answer": {"kind": "question", "answers": [{"id": key, "selected": [value]}]},
    }


def submit(app, tid, question, value, *, baseline=False):
    # Only optional context benchmarks run against an exported, pre-v2.15 tree.
    if baseline:
        key = question["callId"]
        body = {
            "pause_id": question["pauseId"],
            "call_id": key,
            "answer": {"answers": [{"id": key, "selected": [value]}]},
        }
    else:
        body = answer(question, value)
    return app.client.post(f"tasks/{tid}/answers", json=body).status_code


def resume_batch(data, model, admin, pg):
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn) as app:
        cid, tid = app.start("ROUTES", "routes")
        first = {q["call_id"]: q for q in app.wait(cid, tid, "waiting")["actions"]}
        assert set(first) == {"city", "port"}
        assert first["city"]["pause_id"] == first["port"]["pause_id"]
        assert submit(app, tid, first["city"], "East") == 200
        assert app.wait(cid, tid, "waiting")["actions"] == [first["port"]]
        assert len(model.requests) == 1
        with app.chat_events(cid) as frames:
            waiting = next(frames)
        assert waiting["type"] == "snapshot" and waiting["status"] == "waiting"
        assert waiting["task_id"] == tid
        (pending,) = waiting["pending_actions"]
        assert pending["task_id"] == tid and pending["actions"] == [first["port"]]

    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn) as app:
        assert app.wait(cid, tid, "waiting")["actions"] == [first["port"]]
        with app.chat_events(cid) as frames:
            assert next(frames) == waiting
        assert submit(app, tid, first["city"], "East") == 200
        assert submit(app, tid, first["city"], "West") == 409
        assert submit(app, tid, first["port"], "West") == 200
        for (key,) in BATCHES[1:]:
            # An answer commits before the workflow advances to the next pause.
            (q,) = until(
                lambda: app.wait(cid, tid, "waiting")["actions"], f"waiting for {key}"
            )
            assert q["call_id"] == key
            assert submit(app, tid, q, "East") == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert model.actions == [group[0] for group in BATCHES] + ["DONE"]
        with app.chat_events(cid) as frames:
            (done,) = frames
        assert done == {"type": "snapshot", **app.get(f"conversations/{cid}")}
        assert done["status"] == "succeeded" and not done["pending_actions"]
        chat = done["messages"]
        assert all(
            m["task_id"] == tid and m["role"] in ("user", "assistant") for m in chat
        )
        assert len({m["id"] for m in chat}) == len(chat)
        calls = chat_calls(chat)
        assert [p["toolCallId"] for p in calls] == [
            k for group in BATCHES for k in group
        ]
        assert all(
            ("West" if p["toolCallId"] == "port" else "East") in p["result"]
            for p in calls
        )
        assert not db.execute(
            "SELECT 1 FROM pending_action WHERE task_id=%s "
            "AND (resolved_at IS NULL OR payload ? 'state')",
            (tid,),
        ).fetchone()
        assert (
            app.wait(*app.start("CONTINUE", "next", cid))["result"] == "ROUTES CONTINUE"
        )
        messages = model.requests[-1]["messages"]
        answers = [m for m in messages if m["role"] == "tool"]
        assert sorted(m["tool_call_id"] for m in answers) == sorted(
            key for group in BATCHES for key in group
        )
        assert all(
            ("West" if m["tool_call_id"] == "port" else "East") in m["content"]
            for m in answers
        )
        print("PASS chat takeover, 7 pauses, 8 inline answers and inherited history")
    return dsn


@asynccontextmanager
async def running(app, admin):
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test/api/"
        ) as client,
    ):
        auth = await client.post(
            "login/access-token",
            data={"username": "acceptance@example.com", "password": admin},
        )
        token = auth.raise_for_status().json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        yield client
    # DBOS teardown must leave the host event loop's default executor usable.
    await asyncio.to_thread(lambda: None)


async def wait(client, path, tid, target):
    async with asyncio.timeout(30):
        while True:
            response = await client.get(f"{path}/tasks")
            (task,) = response.raise_for_status().json()
            assert task["id"] == tid
            if task["status"] == target:
                return task
            assert task["status"] in ("accepted", "running", "waiting"), task["status"]
            await asyncio.sleep(0.2)


async def start_task(client, key):
    conversation = await client.post("conversations", json={})
    path = f"conversations/{conversation.raise_for_status().json()['id']}"
    admission = await client.post(f"{path}/runs", json={"text": key, "request_id": key})
    return path, admission.raise_for_status().json()["id"]


async def concurrent_admission(client, db):
    """A blocked conversation must hold back model edits, not other conversations."""
    from sqlalchemy import text

    cid = (await client.post("conversations", json={})).raise_for_status().json()["id"]
    path = f"conversations/{cid}"
    catalog = (await client.get("settings/models")).raise_for_status().json()
    profile = {**catalog["models"][0], "revision": catalog["revision"], "name": "Edit"}
    del profile["has_key"], profile["resolved_provider"]
    async with asyncio.timeout(15), asyncio.TaskGroup() as group:
        async with db.engine.begin() as conn:
            await conn.execute(
                text("SELECT id FROM conversation WHERE id=:id FOR UPDATE"), {"id": cid}
            )
            pending = group.create_task(
                client.post(
                    f"{path}/runs", json={"text": "AFTER", "request_id": "AFTER"}
                )
            )
            # Wait for a real lock conflict, independently of machine speed.
            blocked = text(
                "SELECT pid FROM pg_locks WHERE NOT granted "
                "AND :owner = ANY(pg_blocking_pids(pid))"
            )
            owner = await conn.scalar(text("SELECT pg_backend_pid()"))
            while not (reader := await conn.scalar(blocked, {"owner": owner})):
                assert not pending.done(), "admission bypassed the conversation lock"
                await asyncio.sleep(0.02)
            before = await start_task(client, "BEFORE")
            assert (await wait(client, *before, "succeeded"))["result"] == "BEFORE"
            edit = group.create_task(client.put("settings/models", json=profile))
            while not await conn.scalar(blocked, {"owner": reader}):
                assert not edit.done(), "model edit raced admission"
                await asyncio.sleep(0.02)
    assert edit.result().status_code == 409
    print("PASS independent conversations proceed while model edits wait for admission")
    return path, pending.result().raise_for_status().json()["id"]


async def lifespans(data, admin, model):
    # Import only after installing the disposable database and model configuration.
    from dbos import DBOS

    from orchmesh.config import Settings
    from orchmesh.main import app, create_app

    # Fail after launch, when the DBOS registry and the HTTP client are live.
    failure = ValueError("simulated queue failure")
    with patch.object(DBOS, "register_queue_async", side_effect=failure):
        try:
            async with app.router.lifespan_context(app):
                raise AssertionError("unexpected startup")
        except ValueError as exc:
            assert exc is failure
    assert app.state.manager.client is None and app.state.manager.http is None
    await asyncio.to_thread(lambda: None)
    print("PASS partial startup rolled back")

    start = len(model.actions)
    # A different directory bypasses the file lock but shares the DBOS process.
    contender = create_app(Settings(data_dir=data / "other"))
    async with running(app, admin) as client:
        try:
            async with contender.router.lifespan_context(contender):
                raise AssertionError("overlapping services")
        except RuntimeError as exc:
            assert "already owns" in str(exc)
        path, tid = await concurrent_admission(client, app.state.db)
        (question,) = (await wait(client, path, tid, "waiting"))["actions"]
        assert question["call_id"] == "resume"
    async with running(create_app(), admin) as client:
        assert (await wait(client, path, tid, "waiting"))["actions"] == [question]
        response = await client.post(
            f"tasks/{tid}/answers", json=answer(question, "East")
        )
        response.raise_for_status()
        assert (await wait(client, path, tid, "succeeded"))["result"] == "ANSWERED"
        rebound = await start_task(client, "REBOUND")
        assert (await wait(client, *rebound, "succeeded"))["result"] == "REBOUND"
    assert model.actions[start:] == ["BEFORE", "resume", "ANSWERED", "REBOUND"]
    print("PASS contender excluded, clean restart, pending answer and executor")

    # An unfinished model request may repeat. The late reply must never publish.
    received, release = threading.Event(), threading.Event()

    def inflight(user, seen, body):
        assert user == "INFLIGHT"
        if not received.is_set():
            received.set()
            assert release.wait(30)
            return {"content": "LATE"}
        return {"content": "RECOVERED"}

    start = len(model.requests)
    with patch.object(model, "scenario", inflight):
        try:
            async with asyncio.timeout(20), running(app, admin) as client:
                path, tid = await start_task(client, "INFLIGHT")
                assert await asyncio.to_thread(received.wait, 10)
        finally:
            release.set()
        assert not app.state.manager.active_runs
        async with running(create_app(), admin) as client:
            task = await wait(client, path, tid, "succeeded")
            assert task["result"] == "RECOVERED"
        assert len(model.requests) == start + 2
    print("PASS interrupted model request recovered once, late reply discarded")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
    ):
        data = Path(folder)
        admin = secrets.token_urlsafe(24)
        dsn = resume_batch(data, model, admin, pg)
        with patch.dict(os.environ, service_env(data, model, admin, dsn), clear=True):
            asyncio.run(lifespans(data, admin, model))
