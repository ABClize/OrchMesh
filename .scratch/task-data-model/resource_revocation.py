"""Synthetic publisher, user and two loopback MCP services. Run in an archive."""

import asyncio
import secrets
import sys
import tempfile
import threading
from pathlib import Path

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
    protected_journal,
    publish,
    register,
    sign_in,
    tool_names,
    until,
)
from psycopg.rows import dict_row

PINNED = "--pinned" in sys.argv
OWNER_TEXT = "quote SNAPSHOT_V1"
NEW_TEXT = "quote AUTHOR_V2"


def question():
    return call(
        "confirm",
        "ask_user_question",
        questions=[
            {
                "header": "ok",
                "question": "Continue?",
                "options": [{"label": "Yes"}, {"label": "No"}],
            }
        ],
    )


def answer(api_client, task, q):
    api_client(
        f"tasks/{task}/answers",
        pause_id=q["pauseId"],
        call_id=q["callId"],
        answer={"answers": [{"id": "ok", "custom": "Yes"}]},
    )


class Scenario:
    def __init__(self):
        self.ready = threading.Event()
        self.go = threading.Event()
        self.results = {}

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if (
            user in ("KNOWLEDGE", "ARCHIVED", "PERSONAL", "WAIT_ROTATE")
            and "confirm" not in seen
        ):
            return question()
        if user in ("KNOWLEDGE", "ARCHIVED", "PERSONAL", "KEEP"):
            if "read" not in seen:
                return call("read", "search_knowledge", query="quote")
            self.results[user] = seen["read"]
            if user != "ARCHIVED":
                return {"content": "DONE"}
        if user == "HOLD":
            if "out" not in seen:
                return call("out", REMOTE, order="hold")
            self.results["inflight"] = seen["out"]
            if "next" not in seen:
                return call("next", REMOTE, order="after-delete")
            self.results["after"] = seen["next"]
            return {"content": "DONE"}
        if "out" not in seen:
            assert REMOTE in tool_names(body)
            if user == "PREPARED":
                self.ready.set()
                assert self.go.wait(25)
            return call("out", REMOTE, order=user)
        self.results["mcp-" + user] = seen["out"]
        return {"content": "DONE"}


def pause(reader, agent, text):
    cid, task = reader.start(text, text, agent_id=agent)
    q = reader.wait(cid, task, "waiting")["questions"][0]
    return cid, task, q


def finish(reader, waiting):
    cid, tid, q = waiting
    answer(reader, tid, q)
    return reader.wait(cid, tid)["result"]


def put(client, path, **data):
    r = client.client.put(path, json=data)
    r.raise_for_status()


def exercise(pg, folder, model, first, second, credential):
    url, effects, _, marker = first
    dest, later, release, proof = second
    sc = model.scenario
    password, reader_password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    env = {
        "ORCHMESH_MCP_TRUSTED_ORIGINS": dump([x.rsplit("/", 1)[0] for x in (url, dest)])
    }
    dsn, db = connect(*pg)
    with db, api(folder, model, password, dsn, overrides=env) as author:
        asyncio.run(register(dsn, reader_password))
        mid = author("mcp", name="journal", url=url, token=credential)["id"]
        kid = author("context/knowledge", title="terms", content=OWNER_TEXT)["id"]
        definition = {
            "name": "Lookup",
            "instructions": "Check data",
            "tools": [],
            "mcps": [{"id": mid}],
        }
        extra = author("agents", **{**definition, "name": "Pending"})["id"]
        assert (
            author.wait(*author.start("TRIAL", "pending", agent_id="draft:" + extra))[
                "result"
            ]
            == "READY"
        )
        agent = publish(author, "start", {**definition, "knowledge_ids": [kid]})
        aid = publish(
            author, "old", {**definition, "name": "Former", "knowledge_ids": [kid]}
        )
        with sign_in(author, reader_password) as reader:
            assert not reader.get("mcp")
            assert reader.client.delete(f"context/knowledge/{kid}").status_code == 404
            assert reader.client.delete(f"mcp/{mid}").status_code == 404
            private = reader(
                "context/knowledge",
                title="mine",
                content="quote CURRENT_V1",
                agent_id=agent,
            )["id"]
            direct = pause(reader, None, "PERSONAL")
            put(
                reader,
                f"context/knowledge/{private}",
                title="mine",
                content="quote CURRENT_V2",
            )
            assert finish(reader, direct) == "DONE"
            assert "CURRENT_V2" in sc.results["PERSONAL"]
            print(
                "PASS personal knowledge read live by default, even with agent_id set"
            )
            waiting = pause(reader, agent, "KNOWLEDGE")
            archived = pause(reader, aid, "ARCHIVED")
            put(author, f"context/knowledge/{kid}", title="terms", content=NEW_TEXT)
            assert author.client.delete(f"context/knowledge/{kid}").status_code == 409
            author.client.delete(f"agents/{aid}").raise_for_status()
            put(author, f"agents/{agent}", **definition)
            author.client.delete(f"context/knowledge/{kid}").raise_for_status()
            assert OWNER_TEXT in dump(reader.get("agents"))
            print("PASS draft protects source deletion, old release still in gallery")
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with (
        db,
        api(folder, model, password, dsn, overrides=env) as author,
        sign_in(author, reader_password) as reader,
    ):
        for pause_info, case in [(waiting, "KNOWLEDGE"), (archived, "ARCHIVED")]:
            assert finish(reader, pause_info) == "DONE"
            assert "SNAPSHOT_V1" in sc.results[case]
            assert (
                "CURRENT_V2" not in sc.results[case]
                and "AUTHOR_V2" not in sc.results[case]
            )
        assert effects == ["ARCHIVED"] and marker in sc.results["mcp-ARCHIVED"]
        assert (
            reader.client.post(
                f"conversations/{archived[0]}/runs",
                json={"text": "NEW", "request_id": "new"},
            ).status_code
            == 404
        )
        assert (
            reader.wait(*reader.start("KEEP", "keep", agent_id=agent))["result"]
            == "DONE"
        )
        assert "SNAPSHOT_V1" in sc.results["KEEP"]
        print("PASS archive blocks new work. Existing job and frozen data survive")
        old = pause(reader, agent, "WAIT_ROTATE")
        cid, tid = reader.start("PREPARED", "before", agent_id=agent)
        try:
            assert sc.ready.wait(20)
            put(author, f"mcp/{mid}", name="journal", url=dest, clear_credentials=True)
        finally:
            sc.go.set()
        assert reader.wait(cid, tid)["result"] == "DONE"
        assert "MCP_REVOKED" in sc.results["mcp-PREPARED"] and not later
        print("PASS stale tool refused after connector change at dispatch")
        answer(reader, old[1], old[2])

        def finished_old():
            return next(
                (
                    t
                    for t in reader.tasks(old[0])
                    if t["id"] == old[1]
                    and t["status"] in ("failed", "succeeded", "cancelled")
                ),
                None,
            )

        done = until(finished_old, "old task ended", seconds=55)
        assert done["status"] == "failed"
        assert not later and effects == ["ARCHIVED"]
        change = author.client.post(f"agents/{extra}/publish", json={"confirm": True})
        assert change.status_code == (409 if PINNED else 200)
        print("PASS changed config after trial. Publish status", change.status_code)
        print("PASS changed connection while awaiting answer. Outcome", done["status"])
        if PINNED:
            fresh = reader("conversations", agent_id=agent)["id"]
            blocked = reader.client.post(
                f"conversations/{fresh}/runs", json={"text": "NEW", "request_id": "new"}
            )
            assert blocked.status_code == 409 and not later
            print("PASS isolated version check blocks silently switching endpoints")
            publish(author, "new-version", definition, agent)
        assert (
            reader.wait(*reader.start("FRESH", "new-key", agent_id=agent))["result"]
            == "DONE"
        )
        assert later == ["FRESH"] and proof in sc.results["mcp-FRESH"]
        print("PASS latest task uses new endpoint. Republished =", PINNED)
        cid, tid = reader.start("HOLD", "flight", agent_id=agent)
        try:
            until(lambda: "hold" in later, "in flight", seconds=15)
            author.client.delete(f"mcp/{mid}").raise_for_status()
        finally:
            release.set()
        assert reader.wait(cid, tid)["result"] == "DONE"
        assert later == ["FRESH", "hold"]
        assert "MCP_REVOKED" in sc.results["after"]
        with db.cursor(row_factory=dict_row) as cursor:
            receipt = cursor.execute(
                "SELECT receipt FROM task_operation WHERE task_id=%s AND tool=%s",
                (tid, REMOTE),
            ).fetchall()
        assert len(receipt) == 1 and receipt[0]["receipt"] is not None
        assert (proof in dump(receipt)) != PINNED
        assert (proof in sc.results["inflight"]) != PINNED
        if PINNED:
            assert "MCP_RESPONSE_WITHHELD" in sc.results["inflight"]
        assert credential not in dump(model.requests)
        print(
            "PASS deleted while waiting for reply. Already sent response visible =",
            proof in sc.results["inflight"],
            "next blocked",
        )
        res = reader.client.post(
            f"conversations/{cid}/runs", json={"text": "AGAIN", "request_id": "again"}
        )
        assert res.status_code in (409, 422)
        print("PASS new run after deleting connection refused", res.status_code)


if __name__ == "__main__":
    token = secrets.token_urlsafe(24)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        journal(count=2) as second,
        protected_journal(token) as first,
        model_server(Scenario()) as model,
    ):
        exercise(pg, Path(folder), model, first, second, token)
