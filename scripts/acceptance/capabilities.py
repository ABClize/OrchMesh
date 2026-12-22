"""Check default assistant disclosure via HTTP and disposable PostgreSQL.

The model is a local fixture. Optional estimates count compact JSON messages
and tool schemas, not provider-specific framing or billed usage.
"""

import argparse
import json
import secrets
import tempfile
from collections import defaultdict
from pathlib import Path
from uuid import NAMESPACE_DNS, uuid5

from harness import api, call, model_server
from migration import ROOT
from postgres import connect, database, docker
from psycopg.types.json import Json
from runtime_recovery import ask, submit
from toolsets import outcomes

TARGET = "华东运费核算"
AUTHOR = "save_agent_draft"
WRITE = "帮我创建一名核对订单的助手"
DRAFT = {"name": "核对助手", "instructions": "核对金额，仅输出差额。", "tools": []}
GUIDE = "# Skill: agent-creator"


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def tools(body):
    return {tool["function"]["name"] for tool in body.get("tools", [])}


def seed(conn, owner, baseline):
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
                "shareable": False,
                "mcps": [],
            }
            if baseline:
                conn.execute(
                    "INSERT INTO agent_definition "
                    "(id,owner_id,name,description,draft,published_version,"
                    "archived,created_at)"
                    " VALUES (%s,%s,%s,%s,%s,%s,false,'2026-12-21')",
                    (aid, owner, cfg["name"], cfg["description"], Json(cfg), vid),
                )
            else:
                conn.execute(
                    "INSERT INTO agent_definition "
                    "(id,owner_id,draft,published_version,revision,archived,created_at)"
                    " VALUES (%s,%s,%s,%s,1,false,'2026-12-21')",
                    (aid, owner, Json(cfg), vid),
                )
            conn.execute(
                "INSERT INTO agent_version (id,agent_id,definition,created_at)"
                " VALUES (%s,%s,%s,'2026-12-21')",
                (vid, aid, Json({**cfg, "knowledge": []})),
            )
    return str(uuid5(NAMESPACE_DNS, "orchmesh.example.agent-42"))


class Scenario:
    def __init__(self, baseline, encoder):
        self.baseline = baseline
        self.encoder = encoder
        self.phase = "empty"
        self.sent = defaultdict(list)
        self.results = {}
        self.metrics = {}

    def __call__(self, user, seen, body):
        self.sent[self.phase].append(body)
        self.results[self.phase] = seen
        if self.phase in {"write", "explicit", "guess"}:
            if self.baseline and "guide" not in seen:
                return call("guide", "read", path="/skills/agent-creator/SKILL.md")
            if self.phase == "write":
                if not self.baseline and "load" not in seen:
                    return call("load", "load_capability", id="authoring")
                if "confirm" not in seen:
                    return ask("confirm")
            if "save" not in seen:
                return call("save", AUTHOR, **DRAFT)
        if self.phase == "find":
            if "activate" not in seen:
                return call("activate", "load_capability", id="collaboration")
            if "discover" not in seen:
                return call("discover", "discover_agents", query=TARGET)
            if "page" not in seen:
                return call("page", "discover_agents")
        return {"content": "OK"}

    def report(self, app, tid):
        rows = self.sent[self.phase]
        if not self.baseline:
            projection = app.get(f"tasks/{tid}/effective-prompt")["snapshot"]["input"]
            assert set(projection["tools"]) == tools(rows[-1]), (
                self.phase,
                projection["tools"],
                tools(rows[-1]),
            )
        first = rows[0]
        messages = first["messages"]
        prompts = "".join(
            m["content"] for m in messages if m["role"] in {"system", "developer"}
        )
        inputs = [
            compact({k: row[k] for k in ("messages", "tools") if k in row})
            for row in rows
        ]
        metrics = {
            "calls": len(rows),
            "tools": len(tools(first)),
            "tool_bytes": len(compact(first.get("tools", [])).encode()),
            "instruction_bytes": len(prompts.encode()),
            "first_input_bytes": len(inputs[0].encode()),
            "total_input_bytes": sum(len(i.encode()) for i in inputs),
        }
        if self.encoder:
            counts = [len(self.encoder.encode_ordinary(i)) for i in inputs]
            metrics.update(first_o200k=counts[0], total_o200k=sum(counts))
        self.metrics[self.phase] = metrics
        print(
            "METRIC",
            "baseline" if self.baseline else "current",
            self.phase,
            compact(metrics),
            flush=True,
        )
        return first

    def request(self, app, phase, text, cid=None, **options):
        self.phase = phase
        cid, tid = app.start(text, phase, cid, **options)
        assert app.wait(cid, tid)["result"] == "OK"
        if phase == "guess":
            events = app.get(f"tasks/{tid}/history")["events"]
            assert outcomes(events) == [("save", True)]
        return self.report(app, tid)


def check_discovery_and_permissions(app, sc, target):
    sc.request(app, "find", "请找华东运费核算助手，再列出可协作的助手")
    first, loaded, *_ = sc.sent["find"]
    assert target not in compact([first, loaded])
    assert "discover_agents" in tools(loaded) and AUTHOR not in tools(loaded)
    result = json.loads(sc.results["find"]["discover"])
    assert [a["id"] for a in result["agents"]] == [target]
    page = json.loads(sc.results["find"]["page"])
    assert page["total"] == 100 and len(page["agents"]) == page["next_offset"] == 5
    limited = sc.request(app, "limited", "你好", agent_id=target)
    assert not {"load_capability", AUTHOR, "discover_agents"} & tools(limited)
    before = len(app.get("agents?mine=true"))
    sc.request(app, "guess", "猜测未加载的工具")
    assert "orchmesh.agent-draft" not in sc.results["guess"]["save"]
    assert len(app.get("agents?mine=true")) == before


def check_explicit(app, sc):
    choices = app.get("capabilities")["skills"]
    skill = next(s for s in choices if s["name"] == "agent-creator")
    sc.phase = "explicit"
    trial = app("conversations")["id"]
    job = app(
        f"conversations/{trial}/runs",
        request_id="explicit",
        text="/agent-creator " + WRITE,
        skills=[{k: skill[k] for k in ("kind", "id", "revision")}],
    )["id"]
    assert app.wait(trial, job)["result"] == "OK"
    explicit = sc.report(app, job)
    assert "orchmesh.agent-draft" in sc.results["explicit"]["save"]
    if not sc.baseline:
        assert len(sc.sent["explicit"]) == 2
        assert GUIDE in compact(explicit) and AUTHOR in tools(explicit)


def run(checkout, baseline=False, encoder=None):
    sc = Scenario(baseline, encoder)
    admin = secrets.token_hex(20)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as directory,
        model_server(sc) as model,
    ):
        data = Path(directory)
        dsn, db = connect(*pg)
        with db, api(data, model, admin, dsn, checkout=checkout) as app:
            empty = sc.request(app, "empty", "你好")
            target = seed(db, app.get("me")["id"], baseline)
            hundred = sc.request(app, "hundred", "你好")
            assert (TARGET in compact(hundred)) == baseline
            if not baseline:
                assert empty["messages"] == hundred["messages"]
                assert empty["tools"] == hundred["tools"]
                assert "load_capability" in tools(empty)
                assert not {
                    AUTHOR,
                    "save_skill_draft",
                    "discover_agents",
                    "run_command",
                } & tools(empty)
            sc.phase = "write"
            cid, tid = app.start(WRITE, sc.phase)
            action_field = "questions" if baseline else "actions"
            (q,) = app.wait(cid, tid, "waiting")[action_field]

        docker("kill", pg[0])
        docker("start", pg[0])
        dsn, db = connect(*pg)
        with db, api(data, model, admin, dsn, checkout=checkout) as app:
            assert app.wait(cid, tid, "waiting")[action_field] == [q]
            assert submit(app, tid, q, "East", baseline=baseline) == 200
            assert app.wait(cid, tid)["result"] == "OK"
            initial = sc.report(app, tid)
            assert "East" in sc.results["write"]["confirm"]
            assert "orchmesh.agent-draft" in sc.results["write"]["save"]
            assert len(app.get("agents?mine=true")) == 101
            if not baseline:
                assert AUTHOR not in tools(initial) and GUIDE not in compact(initial)
                assert len(sc.sent["write"]) == 4
                for turn in sc.sent["write"][1:3]:
                    assert GUIDE in compact(turn["messages"]) and AUTHOR in tools(turn)
                    assert "save_skill_draft" not in tools(turn)
            follow = sc.request(app, "next", "谢谢", cid)
            if not baseline:
                assert tools(follow) == tools(empty) | {"search_history"}
                assert GUIDE not in compact(follow)
                assert "orchmesh.agent-draft" in compact(follow)
            check_explicit(app, sc)
            if not baseline:
                check_discovery_and_permissions(app, sc, target)
    print("PASS", "baseline" if baseline else "current")
    return sc.metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, help="Also run against a pre-disclosure checkout"
    )
    parser.add_argument(
        "--tokens",
        action="store_true",
        help="Estimate o200k_base tokens on compact JSON",
    )
    args = parser.parse_args()
    encoder = None
    if args.tokens:
        import tiktoken

        encoder = tiktoken.get_encoding("o200k_base")
    before = run(args.baseline.resolve(), True, encoder) if args.baseline else {}
    after = run(ROOT, False, encoder)
    for scenario, old in before.items():
        assert after[scenario]["total_input_bytes"] < old["total_input_bytes"], scenario
