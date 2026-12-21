"""Compare the actual HTTP messages and tools in clean disposable servers."""

import json
import secrets
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch
from uuid import NAMESPACE_DNS, uuid5

import tiktoken
from context_service import (
    MCPServer,
    api,
    call,
    connect,
    database,
    docker,
    dump,
    journal,
    model_server,
    tool_names,
)
from mcp_recovery import configure
from psycopg.types.json import Json
from resource_revocation import answer, question

VARIANT = sys.argv[1]
SNAPSHOT = VARIANT in {"snapshot", "combined"}
NATIVE = VARIANT in {"native", "combined"}
MODE = "linked" if SNAPSHOT or NATIVE else VARIANT
assert MODE in {"base", "page", "groups", "search", "linked"}
ENC = tiktoken.get_encoding("o200k_base")
TARGET = "华东运费核算"
REMOTE = "mcp__journal__shipment_receipt"
AUTHOR = "save_agent_draft"
WRITE = "帮我创建一名核对订单的助手"
DRAFT = {"name": "核对助手", "instructions": "核对金额，仅输出差额。", "tools": []}
TEAM = "请委派华东运费核算助手算运费。"


def count(value):
    return len(
        ENC.encode_ordinary(
            json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        )
    )


def tool_call(label, tool, args):
    data = call(label, tool)
    data["tool_calls"][0]["function"]["arguments"] = json.dumps(args)
    return data


def seed(conn, owner):
    # Deterministic UUIDs, actual user-facing published catalog projection.
    with conn.transaction():
        for i in range(100):
            aid = str(uuid5(NAMESPACE_DNS, f"orchmesh.example.agent-{i}"))
            vid = str(uuid5(NAMESPACE_DNS, f"orchmesh.example.version-{i}"))
            cfg = {
                "name": TARGET if i == 42 else f"区域订单助手{i:03}",
                "description": f"负责区域{i:03}的订单核对，提供数量与金额差异列表。",
                "instructions": "独立核算订单。",
                "tools": [],
                "skills": [],
                "knowledge_ids": [],
                "knowledge": [],
                "mcps": [],
            }
            conn.execute(
                "INSERT INTO agent_definition "
                "(id,owner_id,name,description,draft,published_version,archived,created_at)"
                " VALUES (%s,%s,%s,%s,%s,%s,false,'2026-12-21')",
                (aid, owner, cfg["name"], cfg["description"], Json(cfg), vid),
            )
            conn.execute(
                "INSERT INTO agent_version (id,agent_id,definition,created_at)"
                " VALUES (%s,%s,%s,'2026-12-21')",
                (vid, aid, Json(cfg)),
            )
    return str(uuid5(NAMESPACE_DNS, "orchmesh.example.agent-42"))


class Scenario:
    phase = "empty"
    target = ""
    version = str(uuid5(NAMESPACE_DNS, "orchmesh.example.version-42"))

    def __init__(self):
        self.sent = defaultdict(list)
        self.results = {}
        self.lists = 0

    def __call__(self, user, seen, body):
        tag = "child" if "子任务核算" in user else self.phase
        self.sent[tag].append(body)
        self.results[tag] = seen
        names = tool_names(body)
        if len(self.sent[tag]) > 10:
            return {"content": "LIMIT"}
        if tag in {"write", "explicit"}:
            if AUTHOR not in names and "load" not in seen:
                if MODE == "groups" or NATIVE:
                    return call("load", "load_capability", id="authoring")
                if MODE == "search":
                    return call("load", "search_tools", queries=[AUTHOR])
            if not NATIVE and "guide" not in seen:
                return call("guide", "read", path="/skills/agent-creator/SKILL.md")
            if tag == "write" and "confirm" not in seen:
                return question()
            if "save" not in seen:
                return tool_call("save", AUTHOR, DRAFT)
        if tag == "zh" and "zh-query" not in seen:
            return call("zh-query", "search_tools", queries=["创建智能体"])
        if tag == "team":
            if MODE in {"groups", "linked"} and "activate" not in seen:
                return call("activate", "load_capability", id="collaboration")
            if MODE == "search" and "activate" not in seen:
                return call(
                    "activate",
                    "search_tools",
                    queries=[
                        "discover_agents",
                        "start_agent_task",
                        "wait_for_tasks",
                        "get_task_result",
                    ],
                )
            if MODE != "base" and "discover" not in seen:
                return call("discover", "discover_agents", query=TARGET)
            if "assign" not in seen:
                if self.target not in dump(body) or self.version not in dump(body):
                    return {"content": "missing target"}
                return call(
                    "assign",
                    "start_agent_task",
                    agent_id=self.target,
                    version_id=self.version,
                    work_key="east",
                    task="子任务核算",
                )
            child = json.loads(seen["assign"]).get("task_id")
            if not child:
                return {"content": "unavailable"}
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            if "collect" not in seen:
                return call("collect", "get_task_result", task_id=child)
        if tag in {"mcp", "drift"}:
            if "find" not in seen:
                return call("find", "search_tools", queries=["签收凭证"])
            if "ship" not in seen:
                return call("ship", REMOTE, order="fixture")
        if tag == "list":
            if "discover_agents" not in names and "load-more" not in seen:
                if MODE in {"groups", "linked"}:
                    return call("load-more", "load_capability", id="collaboration")
                return call("load-more", "search_tools", queries=["discover_agents"])
            if "all" not in seen:
                return call("all", "discover_agents")
        return {"content": "CHILD_OK" if tag == "child" else "OK"}

    def report(self, tag, before=0):
        rows = self.sent[tag]
        counts = [count({k: b[k] for k in ("messages", "tools")}) for b in rows]
        print(
            "METRIC",
            VARIANT,
            tag,
            json.dumps(
                {
                    "first": counts[0],
                    "tools": len(tool_names(rows[0])),
                    "schemas": count(rows[0]["tools"]),
                    "messages": count(rows[0]["messages"]),
                    "calls": len(rows),
                    "sum": sum(counts),
                    "tools_by_call": [len(tool_names(b)) for b in rows],
                    "lists": self.lists - before,
                    "author": AUTHOR in tool_names(rows[0]),
                }
            ),
        )
        if tag == "empty":
            print("NAMES", ",".join(sorted(tool_names(rows[0]))))
        if tag == "empty" and MODE == "base":
            print(
                "COST",
                json.dumps({t["function"]["name"]: count(t) for t in rows[0]["tools"]}),
            )

    def request(self, user, tag, text, cid=None, **kwargs):
        self.phase = tag
        old = self.lists
        chat, job = user.start(text, "phase-" + tag, cid, **kwargs)
        result = user.wait(chat, job)["result"]
        self.report(tag, old)
        assert result == "OK", (tag, result)
        return chat


def run(pg, data, model, url, marker, effects):
    sc = model.scenario
    secret = secrets.token_urlsafe(24)
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": json.dumps([url.rsplit("/", 1)[0]])}
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as user:
        sc.request(user, "empty", "你好")
        sc.target = seed(db, user.get("me")["id"])
        sc.request(user, "hundred", "你好")
        assert (TARGET in dump(sc.sent["hundred"])) == (MODE == "base")
        if MODE == "search":
            sc.request(user, "zh", "创建智能体")
            print("ZH", sorted(tool_names(sc.sent["zh"][-1])))
            assert AUTHOR not in tool_names(sc.sent["zh"][-1])
        if MODE in {"groups", "linked", "search"}:
            assert AUTHOR not in tool_names(sc.sent["hundred"][0])
        sc.request(user, "team", TEAM)
        sc.report("child")
        if VARIANT == "combined":
            assert "start_agent_task" not in dump(sc.sent["empty"])
            assert "提供稳定的 work_key" in dump(sc.sent["team"][1])
        assert "CHILD_OK" in sc.results["team"]["collect"]
        assert "authoring" not in dump(sc.sent["child"])
        assert AUTHOR not in tool_names(sc.sent["child"][0])
        sc.request(user, "list", "列出能协作的助手")
        rows = json.loads(sc.results["list"]["all"])["agents"]
        assert len(rows) == (100 if MODE == "base" else 5)
        sc.phase = "write"
        cid, tid = user.start(WRITE, "first-write")
        q = user.wait(cid, tid, "waiting")["questions"][0]
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(data, model, secret, dsn, overrides=env) as user:
        assert user.wait(cid, tid, "waiting")["questions"] == [q]
        answer(user, tid, q)
        assert user.wait(cid, tid)["result"] == "OK"
        sc.report("write")
        if NATIVE:
            for i in (1, 2):
                assert "创建专用智能体" in dump(sc.sent["write"][i])
                assert "save_skill_draft" not in tool_names(sc.sent["write"][i])
            assert "创建专用智能体" not in dump(sc.sent["write"][0])
            assert "guide" not in sc.results["write"]
        else:
            assert "创建专用智能体" in sc.results["write"]["guide"]
        assert "orchmesh.agent-draft" in sc.results["write"]["save"], sc.results[
            "write"
        ]["save"][:120]
        assert len(user.get("agents?mine=true")) == 101
        sc.request(user, "next", "谢谢", cid)
        if MODE == "linked":
            assert AUTHOR in tool_names(sc.sent["write"][1])
            assert AUTHOR in tool_names(sc.sent["write"][2])
            assert AUTHOR not in tool_names(sc.sent["next"][0])
        if VARIANT == "combined":
            print("OLD_GUIDE", "创建专用智能体" in dump(sc.sent["next"]))
            assert "创建专用智能体" in dump(sc.sent["next"])
        choices = user.get("capabilities")["skills"]
        skill = next(s for s in choices if s["name"] == "agent-creator")
        sc.phase = "explicit"
        trial = user("conversations")["id"]
        job = user(
            f"conversations/{trial}/runs",
            request_id="explicit",
            text="/agent-creator " + WRITE,
            skills=[{k: skill[k] for k in ("kind", "id", "revision")}],
        )["id"]
        assert user.wait(trial, job)["result"] == "OK"
        sc.report("explicit")
        assert "orchmesh.agent-draft" in sc.results["explicit"]["save"]
        if MODE in {"groups", "linked"}:
            assert AUTHOR in tool_names(sc.sent["explicit"][0])
        if NATIVE:
            assert "创建专用智能体" in dump(sc.sent["explicit"][0])
            assert len(sc.sent["explicit"]) == 2
        server = configure(user, url, "on-demand")
        assert "_catalog" not in dump(user.get("mcp"))
        sc.lists = 0
        sc.request(user, "idle", "你好")
        assert sc.lists == (0 if SNAPSHOT else 1)
        assert "search_tools" in tool_names(sc.sent["idle"][0])
        assert REMOTE not in tool_names(sc.sent["idle"][0])
        mcp_chat = sc.request(user, "mcp", "查询签收凭证")
        assert sc.lists == (1 if SNAPSHOT else 3), sc.lists
        assert marker in sc.results["mcp"]["ship"] and effects == ["fixture"]
        assert REMOTE in tool_names(sc.sent["mcp"][-1])
        if VARIANT == "combined":
            sc.request(user, "follow", "谢谢", mcp_chat)
            print("OLD_MCP", REMOTE in tool_names(sc.sent["follow"][0]))
            assert REMOTE in tool_names(sc.sent["follow"][0])
            assert sc.lists == 1
        sc.request(user, "limited", "核算金额", agent_id=sc.target)
        assert not {
            "load_capability",
            AUTHOR,
            "discover_agents",
            "search_tools",
            "run_command",
        } & tool_names(sc.sent["limited"][0])
        assert "agent-creator" not in dump(sc.sent["limited"][0])
        for i in range(20):
            user("context/memory", content=(f"规则{i:02} 请使用公制和中文表格。" * 12))
        sc.request(user, "prefs", "你好")
        if SNAPSHOT:
            with db.transaction():
                probe_row = db.execute(
                    "SELECT last_probe FROM mcp_server WHERE id=%s", [server]
                ).fetchone()
                assert isinstance(probe_row, dict)
                snapshot = probe_row.get("last_probe")
                assert isinstance(snapshot, dict)
                entry = next(t for t in snapshot["_catalog"] if t["name"] == REMOTE)
                entry["description"] += " 已过期"
                db.execute(
                    "UPDATE mcp_server SET last_probe=%s WHERE id=%s",
                    [Json(snapshot), server],
                )
            sc.request(user, "drift", "查询签收凭证")
            assert "MCP_NOT_SENT" in sc.results["drift"]["ship"]
            assert effects == ["fixture"]
        print("PASS", VARIANT, "recovery, draft, delegation, two roles, MCP")


if __name__ == "__main__":
    scenario = Scenario()
    original = MCPServer.list_tools

    async def counted(server):
        scenario.lists += 1
        return await original(server)

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as root,
        patch.object(MCPServer, "list_tools", counted),
        journal(count=99) as (url, effects, _, marker),
        model_server(scenario) as model,
    ):
        run(pg, Path(root), model, url, marker, effects)
