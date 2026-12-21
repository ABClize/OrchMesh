"""Interaction contract, on a git archive, loopback services & disposable PostgreSQL."""

import asyncio
import secrets
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from context_service import (
    REMOTE,
    api,
    call,
    connect,
    database,
    docker,
    dump,
    journal,
    model_server,
    register,
    sign_in,
    tool_names,
    until,
)
from mcp_recovery import configure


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


def together(*outputs):
    return {
        "tool_calls": [
            {**output["tool_calls"][0], "index": i} for i, output in enumerate(outputs)
        ]
    }


class Scenario:
    def __init__(self):
        self.done = {}

    def __call__(self, user, seen, body):
        if "UNKNOWN" in user or "NEXT_ROOT" in user:
            fresh = "NEXT_ROOT" in user
            if REMOTE not in tool_names(body):
                return call(
                    "fresh_lookup" if fresh else "first_lookup",
                    "search_tools",
                    queries=["签收凭证"],
                )
            if fresh:
                if "next" not in seen:
                    return call("next", REMOTE, order="hold")
                self.done["fresh"] = seen["next"]
                return {"content": "FRESH"}
            if "original" not in seen:
                return call("original", REMOTE, order="hold")
            if "repeat" not in seen:
                return call("repeat", REMOTE, order="hold")
            self.done["unknown"] = seen
            return {"content": "UNKNOWN_ACK"}
        if user in {"PAIR", "STOP", "EXPIRE"}:
            if not seen:
                return together(ask("city"), ask("port"))
        else:
            if "lookup" not in seen:
                return call("lookup", "search_tools", queries=["签收凭证"])
            if "ship" not in seen:
                return together(ask("city"), call("ship", REMOTE, order=user))
        self.done[user] = dict(seen)
        return {"content": "DONE"}


def answer(key, city="East"):
    return {"answers": [{"id": key, "selected": [city]}]}


def submit(app, tid, q, value):
    return app.client.post(
        f"tasks/{tid}/answers",
        json={"pause_id": q["pauseId"], "call_id": q["callId"], "answer": value},
    ).status_code


def items(app, cid, tid):
    return {q["callId"]: q for q in app.wait(cid, tid, "waiting")["questions"]}


def race(app, tid, q, *payloads):
    barrier = Barrier(len(payloads))

    def send(payload):
        barrier.wait(6)
        return submit(app, tid, q, payload)

    with ThreadPoolExecutor(len(payloads)) as pool:
        return list(pool.map(send, payloads))


def pending(db, tid):
    rows = db.execute(
        "SELECT call_id,resolved_at IS NOT NULL AS done FROM "
        "pending_action WHERE task_id=%s",
        (tid,),
    ).fetchall()
    return {r["call_id"]: r["done"] for r in rows}


def base(pg, data, model, secret, remote):
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn) as app:
        reader = secrets.token_urlsafe(20)
        asyncio.run(register(dsn, reader))
        cid, tid = app.start("PAIR", "pair")
        qs = items(app, cid, tid)
        assert set(qs) == {"city", "port"}, qs
        q = qs["city"]
        with sign_in(app, reader) as other:
            assert submit(other, tid, q, answer("city")) == 404
        assert submit(app, tid, {**q, "pauseId": "old"}, answer("city")) == 409
        assert submit(app, tid, q, answer("port")) == 422
        assert submit(app, tid, q, {"acknowledge": True}) == 422
        assert race(app, tid, q, answer("city"), answer("city")) == [200, 200]
        assert pending(db, tid) == {"city": True, "port": False}
        assert items(app, cid, tid) == {"port": qs["port"]}
        assert len(model.requests) == 1
        print(
            "PASS same answer twice, wrong owner/round/header/ack "
            "rejected, no partial continuation"
        )
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn) as app:
        assert items(app, cid, tid) == {"port": qs["port"]}
        codes = race(app, tid, qs["port"], answer("port"), answer("port", "West"))
        assert sorted(codes) == [200, 409], codes
        assert app.wait(cid, tid)["result"] == "DONE"
        results = model.scenario.done["PAIR"]
        assert set(results) == {"city", "port"} and "East" in results["city"]
        assert ("East" if codes[0] == 200 else "West") in results["port"]
        assert submit(app, tid, q, answer("city")) == 200
        assert submit(app, tid, q, answer("city", "West")) == 409
        assert len(model.requests) == 2, model.actions
        print(
            "PASS API and PG hard restart, same remaining call, "
            "conflicting answers 200/409, one continuation"
        )
        cid, tid = app.start("STOP", "stop")
        qs = items(app, cid, tid)
        assert submit(app, tid, qs["city"], answer("city")) == 200
        app(f"conversations/{cid}/stop", task_id=tid)
        app.wait(cid, tid, "cancelled")
        assert submit(app, tid, qs["port"], answer("port")) == 409
        assert submit(app, tid, qs["city"], answer("city")) == 200
        assert sorted(pending(db, tid).values()) == [True, True]
        assert len(model.requests) == 3
        print(
            "PASS stop closes unanswered items, old success "
            "remains idempotent, no model continuation"
        )
    dsn, db = connect(*pg)
    with (
        db,
        api(
            data, model, secret, dsn, overrides={"ORCHMESH_QUESTION_TIMEOUT": "3"}
        ) as app,
    ):
        cid, tid = app.start("EXPIRE", "expire")
        qs = items(app, cid, tid)
        assert submit(app, tid, qs["city"], answer("city")) == 200
        app.wait(cid, tid, "expired", seconds=15)
        assert submit(app, tid, qs["port"], answer("port")) == 409
        assert len(model.requests) == 4
        print("PASS 3s timeout of one remaining call expires Task, no continuation")


def boundary(pg, data, model, secret, remote):
    url, effects, release, marker = remote
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url.rsplit("/", 1)[0]])}
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        configure(app, url, "on-demand")
        cid, tid = app.start("UNKNOWN", "before")
        until(lambda: effects == ["hold"], "journal called")
    release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        q = items(app, cid, tid)["original"]
        assert q["review"] is True
        assert submit(app, tid, q, {"approve": True}) == 422
        assert submit(app, tid, q, {"acknowledge": True}) == 200
        assert app.wait(cid, tid)["result"] == "UNKNOWN_ACK"
        assert effects == ["hold"]
        for key in ("original", "repeat"):
            assert "unknown" in model.scenario.done["unknown"][key]
        print(
            "PASS unknown outcome acknowledged, new call ID in "
            "same Task gets unknown again, effects=1"
        )
        _, tid2 = app.start("NEXT_ROOT", "after", cid)
        assert tid != tid2
        assert app.wait(cid, tid2)["result"] == "FRESH"
        assert marker in model.scenario.done["fresh"]
        assert effects == ["hold", "hold"], effects
        print(
            "OBSERVED same conversation, explicitly new root, "
            "model repeats identical args and server receives them, effects=2"
        )


def mixed(pg, data, model, secret, remote):
    url, effects, release, _ = remote
    env = {
        "ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url.rsplit("/", 1)[0]]),
        "ORCHMESH_QUESTION_TIMEOUT": "4",
    }
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        configure(app, url, "on-demand")
        cid, tid = app.start("hold", "mixed")
        until(lambda: effects == ["hold"], "journal called")
    release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        qs = items(app, cid, tid)
        assert set(qs) == {"city", "ship"} and qs["ship"]["review"], qs
        if mode != "mixed":
            assert app.get(f"conversations/{cid}")["unknown_operations"] == 0
        if mode == "cancel":
            app(f"conversations/{cid}/stop", task_id=tid)
        outcome = "cancelled" if mode == "cancel" else "expired"
        ended = app.wait(cid, tid, outcome, seconds=20)
        assert ended["questions"] == [] and ended["reasons"] == []
        assert not app.get(f"conversations/{cid}")["pending_questions"]
        assert db.execute(
            "SELECT 1 FROM task_operation WHERE task_id=%s AND receipt IS NULL", (tid,)
        ).fetchall()
        assert effects == ["hold"]
        assert submit(app, tid, qs["ship"], {"acknowledge": True}) == 409
        print(
            "OBSERVED", outcome, "review gone, receipt missing, error=", ended["error"]
        )
        if mode != "mixed":
            assert app.get(f"conversations/{cid}")["unknown_operations"] == 1
            unrelated = app("conversations")["id"]
            assert app.get(f"conversations/{unrelated}")["unknown_operations"] == 0
            print("PASS separate warning persists for affected conversation only")


def variant(pg, data, model, secret, remote):
    url, effects, release, marker = remote
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url.rsplit("/", 1)[0]])}
    dsn, db = connect(*pg)
    yes, no = {"approve": True}, {"approve": False}

    def start(app, order):
        cid, tid = app.start(order, order)
        qs = items(app, cid, tid)
        assert set(qs) == {"ship", "city"}, qs
        assert qs["ship"]["kind"] == "approval" and qs["ship"]["order"] == order
        assert not db.execute(
            "SELECT 1 FROM task_operation WHERE task_id=%s AND tool=%s", (tid, REMOTE)
        ).fetchall()
        return cid, tid, qs

    with db, api(data, model, secret, dsn, overrides=env) as app:
        mid = configure(app, url, "on-demand")
        cid, tid, qs = start(app, "DENY")
        for bad in (
            answer("city"),
            {"acknowledge": True},
            {"approve": 1},
            {**yes, "override_args": {"order": "other"}},
        ):
            assert submit(app, tid, qs["ship"], bad) == 422
        assert submit(app, tid, qs["city"], yes) == 422
        assert submit(app, tid, qs["ship"], no) == 200
        assert submit(app, tid, qs["city"], answer("city")) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert "DENIED_BY_OWNER" in model.scenario.done["DENY"]["ship"]
        assert not effects
        print(
            "PASS rejected cross-kind, integer, override_args; "
            "denial reaches model without MCP call"
        )
        cid, tid, qs = start(app, "ALLOW")
        assert race(app, tid, qs["ship"], yes, yes) == [200, 200]
        assert submit(app, tid, qs["ship"], no) == 409
        assert set(items(app, cid, tid)) == {"city"}
        assert not effects
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        assert set(items(app, cid, tid)) == {"city"}
        assert not effects
        assert submit(app, tid, qs["city"], answer("city")) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert effects == ["ALLOW"], effects
        assert marker in model.scenario.done["ALLOW"]["ship"]
        assert "East" in model.scenario.done["ALLOW"]["city"]
        print(
            "PASS approval+question, restart PG/API after double "
            "approval, only final answer triggers one real MCP call"
        )
        cid, tid, qs = start(app, "CANCEL")
        assert submit(app, tid, qs["ship"], yes) == 200
        app(f"conversations/{cid}/stop", task_id=tid)
        app.wait(cid, tid, "cancelled")
        assert submit(app, tid, qs["city"], answer("city")) == 409 and effects == [
            "ALLOW"
        ]
        print("PASS cancellation after approval before all answers, no dispatch")
        cid, tid, qs = start(app, "hold")
        assert submit(app, tid, qs["city"], answer("city")) == 200
        assert submit(app, tid, qs["ship"], yes) == 200
        until(lambda: effects == ["ALLOW", "hold"], "approved dispatch")
    release.set()
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as app:
        after = items(app, cid, tid)
        assert set(after) == {"ship"} and after["ship"]["review"] is True, after
        q = after["ship"]
        assert app.get(f"conversations/{cid}")["unknown_operations"] == 0
        assert q["pauseId"] != qs["ship"]["pauseId"]
        assert submit(app, tid, qs["ship"], yes) == 200
        assert submit(app, tid, q, yes) == 422
        assert submit(app, tid, q, {"acknowledge": True}) == 200
        assert app.wait(cid, tid)["result"] == "DONE"
        assert "unknown" in model.scenario.done["hold"]["ship"]
        assert app.get(f"conversations/{cid}")["unknown_operations"] == 1
        assert effects == ["ALLOW", "hold"]
        print(
            "PASS killed API after effect, same call in new "
            "review round, no reissue or fabricated success"
        )
        cid, tid, qs = start(app, "REVOKE")
        assert submit(app, tid, qs["ship"], yes) == 200
        app.client.put(
            f"mcp/{mid}/state", json={"id": mid, "enabled": False}
        ).raise_for_status()
        assert submit(app, tid, qs["city"], answer("city")) == 200
        app.wait(cid, tid, "failed")
        assert effects == ["ALLOW", "hold"]
        print("PASS grant disabled after approval, task failed without dispatch")


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
        journal() as remote,
    ):
        mode = sys.argv[1]
        {
            "base": base,
            "boundary": boundary,
            "mixed": mixed,
            "variant": variant,
            "notice": mixed,
            "cancel": mixed,
        }[mode](pg, Path(folder), model, secrets.token_urlsafe(24), remote)
