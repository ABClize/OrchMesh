"""Run from a disposable archive with window_run.sh. No external model."""

import asyncio
import json
import re
import secrets
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import asyncpg
import tiktoken
from context_service import (
    api,
    call,
    connect,
    database,
    docker,
    dump,
    model_server,
    publish,
    tool_names,
)
from pydantic_ai_harness.conversation_search import ConversationStoreHistorySource
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from resource_revocation import answer, question

MODE = sys.argv[1]
assert MODE in {"base", "truncate", "page", "spill", "view", "guard"}
ENC = tiktoken.get_encoding("o200k_base")
MIDDLE = "核价基准价为 731 元"
EVIDENCE = "evidenceorch"
NOTE = "rememberorch"
LEGACY = "earliestorch"
PRIVATE = "siblingorch"
TAIL = "复核结论为 621 元"
CHILD_TEXT = "BEGIN " + "华东订单复核明细。" * 300 + TAIL
REPEATS = 5


def tokens(request):
    subset = {key: request[key] for key in ("messages", "tools")}
    return len(
        ENC.encode_ordinary(
            json.dumps(subset, ensure_ascii=False, separators=(",", ":"))
        )
    )


def read_back(label, result, *, offset=0, tail=False):
    handle = re.search(r"stored to handle '([^']+)'", result)
    if not handle:
        return {"content": "NO_HANDLE"}
    return call(
        label,
        "read_tool_result",
        handle=handle[1],
        unit="bytes",
        from_end=tail,
        offset=offset,
        limit=840,
    )


class Scenario:
    tag = ""
    aid = ""

    def __init__(self):
        self.requests = defaultdict(list)
        self.returns = {}

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        tag = "child" if "WORKERBRIEF" in user else self.tag
        self.requests[tag].append(body)
        self.returns[tag] = seen
        if len(self.requests[tag]) > 14:
            return {"content": "LOOP"}
        if tag == "child":
            return {"content": CHILD_TEXT}
        if tag in ("short", "long") and "find" not in seen:
            return call(
                "find",
                "search_knowledge",
                query="核价基准" if tag == "long" else "票据",
            )
        if tag == "long" and MODE == "spill" and "excerpt" not in seen:
            return read_back("excerpt", seen["find"], offset=6050)
        if tag == "save" and "remember" not in seen:
            return call("remember", "remember_preference", content=NOTE)
        if tag in {"resume", "keep"} and "confirm" not in seen:
            return question()
        if tag in {"collect", "single"}:
            if "assign" not in seen:
                return call(
                    "assign",
                    "start_agent_task",
                    agent_id=self.aid,
                    work_key="audit",
                    task="WORKERBRIEF",
                )
            child = json.loads(seen["assign"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            for i in range(REPEATS if tag == "collect" else 1):
                if "read" + str(i) not in seen:
                    return call("read" + str(i), "get_task_result", task_id=child)
            if MODE == "guard" and tag == "collect" and "more" not in seen:
                start = json.loads(seen["read0"])["next_offset"]
                return call("more", "get_task_result", task_id=child, offset=start)
            if MODE == "spill" and "last" not in seen:
                return read_back("last", seen["read0"], tail=True)
            if MODE in {"page", "view"} and "last" not in seen:
                length = json.loads(seen["read0"])["result_chars"]
                return call(
                    "last", "get_task_result", task_id=child, offset=length - 120
                )
        return {"content": "OK"}

    def measure(self, tag, job):
        rows = self.requests[tag]
        counts = [tokens(row) for row in rows]
        print("WINDOW", MODE, tag, job["status"], counts, sum(counts))
        if job["status"] == "failed":
            assert "上下文窗口" in job["error"], job["error"][:60]
        else:
            assert job["result"] == "OK"

    def run(self, app, tag, text, cid=None):
        self.tag = tag
        chat, tid = app.start(text, tag, cid)

        def terminal():
            row = next(t for t in app.tasks(chat) if t["id"] == tid)
            return row if row["status"] in ("succeeded", "failed") else None

        from postgres import until

        job = until(terminal, tag)
        self.measure(tag, job)
        return chat, tid, job["status"]


async def recall(dsn, owner, session, other, saved):
    pg = await asyncpg.connect(dsn)
    try:
        async with pg.transaction():
            store = PostgresConversationStore(connection=pg, table="orchmesh_ai")

            history = await store.load(saved, scope=owner)
            assert history
            persisted = "profileorch" in repr(history.messages)
            print("PERSISTED", MODE, persisted)
            assert persisted == (MODE not in {"view", "guard"})

            async def count(query, sid, scope=owner, cap=500):
                src = ConversationStoreHistorySource(
                    store, conversation_scope=scope, max_scanned_messages=cap
                )
                result = await src.search(
                    query, conversation_id=sid, run_id=None, limit=5, context_lines=0
                )
                return len(result)

            results = {
                "fork_first": await count(LEGACY, session),
                "fork_recent_only": await count(LEGACY, session, cap=2),
                "other_chat": await count(PRIVATE, session),
                "all_chats": await count(PRIVATE, None),
                "other_owner": await count(LEGACY, session, scope="other-owner"),
                "deleted_knowledge_in_tool_result": await count(EVIDENCE, other),
            }
            print("RECALL", MODE, results)
            assert results["fork_first"] and results["all_chats"]
            assert results["deleted_knowledge_in_tool_result"]
            assert not any(
                results[k] for k in ("fork_recent_only", "other_chat", "other_owner")
            )
    finally:
        await pg.close()


def run(pg, folder, model):
    dsn, db = connect(*pg)
    secret = secrets.token_urlsafe(24)
    profile = {
        "key": "default",
        "name": "Local",
        "id": "local-model",
        "api_key": "local-only",
        "base_url": f"http://127.0.0.1:{model.server_port}/v1",
        "context_window": 16384,
        "max_output_tokens": 4096,
    }
    env = {"ORCHMESH_MODELS": json.dumps([profile])}
    sc = model.scenario
    with db, api(folder, model, secret, dsn, overrides=env) as app:
        owner = app.get("me")["id"]
        sc.run(app, "hello", "你好")
        print(
            "READERS",
            MODE,
            sorted(
                tool_names(sc.requests["hello"][0])
                & {"read_tool_result", "grep_tool_result"}
            ),
        )
        sc.run(app, "sibling", PRIVATE)
        note = app("context/memory", content="profileorch")["id"]
        c, savejob, _ = sc.run(app, "save", "保存稳定偏好")
        assert all(
            dump(request).count("profileorch") == 1 for request in sc.requests["save"]
        )
        print(
            "PROFILE",
            MODE,
            [
                m["role"]
                for m in sc.requests["save"][0]["messages"]
                if "profileorch" in dump(m)
            ],
        )
        saved = json.loads(sc.returns["save"]["remember"])["memory_id"]
        for item in (saved, note):
            app.client.delete(f"context/memory/{item}").raise_for_status()
        app.client.put("memory-settings", json={"enabled": False}).raise_for_status()
        sc.run(app, "erased", "再问一次", c)
        sc.run(app, "fresh", "再问一次")
        old = sc.requests["erased"][0]
        assert "remember_preference" not in tool_names(old)
        assert NOTE not in dump(sc.requests["fresh"])
        assert "profileorch" not in dump(old)
        assert (NOTE in dump(old)) == (MODE != "guard")
        print(
            "DELETE",
            MODE,
            "profile",
            "profileorch" in dump(old),
            "tool_argument",
            NOTE in dump(old),
        )
        app.client.put("memory-settings", json={"enabled": True}).raise_for_status()
        doc = app("context/knowledge", title="凭证", content="票据 " + EVIDENCE)["id"]
        c, _, ok = sc.run(app, "short", "查票据")
        assert ok == "succeeded" and EVIDENCE in sc.returns["short"]["find"]
        assert EVIDENCE not in dump(sc.requests["short"][0])
        app.client.delete("context/knowledge/" + doc).raise_for_status()
        _, kjob, _ = sc.run(app, "afterdoc", "谢谢", c)
        print(
            "DOC",
            MODE,
            "still_in_history",
            EVIDENCE in dump(sc.requests["afterdoc"][0]),
        )

        assert (EVIDENCE in dump(sc.requests["afterdoc"][0])) == (MODE != "guard")

        def session(tid):
            row = db.execute(
                "SELECT session_key FROM task_input WHERE task_id=%s", [tid]
            ).fetchone()
            assert isinstance(row, dict)
            return row.get("session_key")

        chat = None
        tid = ""
        for i in range(6):
            tag = f"history{i}"
            lead = LEGACY if not i else f"later{i}"
            chat, tid, ok = sc.run(app, tag, lead + " " + "核验清单。" * 680, chat)
            assert ok == "succeeded"
        assert chat is not None
        assert LEGACY not in dump(sc.requests["history5"])
        assert LEGACY in dump(app.get("conversations/" + chat)["messages"])
        prompt = app.get(f"tasks/{tid}/effective-prompt")["snapshot"]["input"]
        print("OMITTED", MODE, prompt["omitted_messages"])
        asyncio.run(recall(dsn, owner, session(tid), session(kjob), session(savejob)))
        for i in range(10):
            app(
                "context/knowledge",
                title=f"文件{i}",
                content="常规条款。" * 420 + MIDDLE + "，" + "附录内容。" * 420,
            )
        _, _, status = sc.run(app, "long", "查本次核价")
        evidence = sc.returns["long"].get("find", "")
        print(
            "KNOWLEDGE",
            MODE,
            len(evidence),
            MIDDLE in evidence,
            "truncated" in evidence,
        )
        assert status == ("failed" if MODE == "base" else "succeeded")
        assert (MIDDLE in evidence) == (MODE in {"page", "view", "guard"})
        if MODE == "spill":
            excerpt = sc.returns["long"].get("excerpt", "")
            print("SPILL", len(excerpt), MIDDLE in excerpt)
            assert MIDDLE in excerpt, excerpt[:90]
        sc.aid = publish(
            app, "trial", {"name": "审计助手", "instructions": "核对明细", "tools": []}
        )
        _, _, once = sc.run(app, "single", "委派一次")
        assert once == "succeeded"
        reply = sc.returns["single"]
        assert TAIL in reply.get("last", reply["read0"])
        try:
            parsed = json.loads(reply["read0"])
            valid = isinstance(parsed, dict) and "task_id" in parsed
        except ValueError:
            valid = False
        print("CHILD", MODE, "valid_object", valid)
        assert valid == (MODE not in {"truncate", "spill"})
        _, _, status = sc.run(app, "collect", "委派核查")
        replies = sc.returns["collect"]
        print(
            "RESULT",
            MODE,
            status,
            [
                (key, len(val), TAIL in val)
                for key, val in replies.items()
                if key.startswith("read") or key == "last"
            ],
        )
        assert status == ("failed" if MODE == "base" else "succeeded")
        assert len(sc.requests["child"]) == 2
        if MODE == "guard":
            assert json.loads(replies["more"])["result"] == CHILD_TEXT[240:720]
            assert TAIL in replies["read0"]
        if MODE in {"page", "view"}:
            assert TAIL in replies["last"]
        for i in range(20):
            app("context/memory", content=f"note{i} " + "用表格核对订单结算。" * 110)
        _, _, status = sc.run(app, "heavy", "你好")
        assert status == (
            "succeeded" if MODE in {"page", "view", "guard"} else "failed"
        )
        for item in app.get("context/memory"):
            app.client.delete("context/memory/" + item["id"]).raise_for_status()
        app("context/memory", content="beforewaitorch")
        sc.tag = "keep"
        kept, job = app.start("先提问再继续", "still-enabled")
        q = app.wait(kept, job, "waiting")["questions"][0]
        answer(app, job, q)
        sc.measure("keep", app.wait(kept, job))
        print(
            "KEPT",
            MODE,
            [dump(row).count("beforewaitorch") for row in sc.requests["keep"]],
        )
        assert all(
            dump(row).count("beforewaitorch") == 1 for row in sc.requests["keep"]
        )
        sc.tag = "resume"
        cid, tid = app.start("先提问再继续", "wait")
        q = app.wait(cid, tid, "waiting")["questions"][0]
        assert "beforewaitorch" in dump(sc.requests["resume"][0])
        app.client.put("memory-settings", json={"enabled": False}).raise_for_status()
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn, overrides=env) as app:
        assert app.wait(cid, tid, "waiting")["questions"] == [q]
        answer(app, tid, q)
        sc.measure("resume", app.wait(cid, tid))
        last = sc.requests["resume"][-1]
        print(
            "RESUME",
            MODE,
            "preference",
            "beforewaitorch" in dump(last),
            "write_tool",
            "remember_preference" in tool_names(last),
        )
        assert "beforewaitorch" not in dump(last)
        assert "remember_preference" not in tool_names(last)
        print("PASS", MODE)


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as root,
        model_server(Scenario()) as model,
    ):
        run(pg, Path(root), model)
