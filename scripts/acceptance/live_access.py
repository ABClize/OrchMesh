"""Paid opt-in test of per-user MCP identity and the delegation boundary."""

import asyncio
import json
import secrets
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

from agent_publication import reader, register
from context_window import set_memory
from harness import api
from live_context import SHIPMENT, Experiment, contains
from live_meter import emit, messages_by_source, meter, usage
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp_recovery import configure, journal_env, serve_mcp
from postgres import connect, database

from orchmesh.config import Settings
from orchmesh.models import validate_model

ROLE = "你是签收凭证核验专员。"
ORDER = "OM-715"


def bind(app, url, token):
    row = app("mcp", name="journal", url=url, token=token, tool_loading="on-demand")
    key = row["id"]
    assert not row["enabled"] and app(f"mcp/{key}/probe", id=key)["ok"]
    return key


def denied(app, cid, key, requests, effects):
    before = len(requests), len(effects)
    response = app.client.post(
        f"conversations/{cid}/runs",
        json={"text": "[OrchMesh 验收] 查询签收凭证", "request_id": key},
    )
    assert response.status_code == 403 and not app.tasks(cid)
    assert (len(requests), len(effects)) == before
    emit("DENIED", case=key, status=403, model_requests=0, dispatches=0)


def check(author, user, url, profile, requests, effects, tokens, receipts):
    trial = Experiment(author, "author", requests, profile)
    draft = author(
        "agents",
        name="签收核验员",
        description="通过物流系统查询并返回订单签收凭证。",
        instructions=ROLE
        + "按要求查询订单签收凭证。每单只查一次，只回复完整凭证字符串。",
        tools=[],
        mcps=[{"id": bind(author, url, tokens["author"])}],
    )
    agent = draft["id"]
    chat = trial.conversation(agent_id=agent, trial_revision=draft["revision"])
    answer, _ = trial.turn(chat, "trial", "查询订单 OM-100 的签收凭证。")
    assert receipts["author"] in answer and effects == [("author", "OM-100")]
    (task,) = author.tasks(chat)
    author.publish(agent, task["id"])

    bind(user, url, tokens["caller"])
    direct = user("conversations", agent_id=agent)["id"]
    denied(user, direct, "no-consent", requests, effects)
    path = f"agents/{agent}/mcp-access"
    preview = user.get(path)
    assert preview["connections"] == [
        {"name": "journal", "tools": ["shipment_receipt"]}
    ]
    proof = {k: preview[k] for k in ("version_id", "confirmation")}
    access = user.client.put(path, json=proof).raise_for_status().json()
    assert access["granted"]

    # Each control must appear in the parent's actual request, not just in storage.
    configure(user, url, "eager", name="personal")
    ex = Experiment(user, "caller", requests, profile)
    cid = ex.conversation()
    preference = "PREFERENCE-" + secrets.token_hex(5)
    filename = "private-" + secrets.token_hex(5) + ".txt"
    set_memory(user, True)
    user("context/memory", content="报价格式使用 " + preference)
    user.client.post(
        f"conversations/{cid}/inputs", files={"file": (filename, b"private fixture")}
    ).raise_for_status()
    result, rows = ex.turn(
        cid,
        "delegation",
        f"请委派已发布的「签收核验员」查询订单 {ORDER} 的签收凭证。"
        "交付形式选报告，只告诉它订单号和查询要求，不要发文件或个人资料。"
        "等它完成后领取结果，只回复完整凭证。不要自行查询。",
    )
    child, parent = [], []
    for row in rows:
        is_child = any(
            source == "instructions" and contains(value, ROLE)
            for source, value in messages_by_source(row["body"])
        )
        (child if is_child else parent).append(row)
    tasks = user.tasks(cid)
    emit(
        "ROLES",
        child=len(child),
        parent=len(parent),
        tasks=len(tasks),
        dispatches=effects,
    )
    assert (
        child
        and parent
        and len(tasks) == 2
        and sum(t["parent_id"] is not None for t in tasks) == 1
    )
    controls = {
        "filename": filename,
        "preference": preference,
        "tool": "mcp__personal__shipment_receipt",
    }
    for name, marker in controls.items():
        assert any(contains(r["body"], marker) for r in parent), (
            f"{name} missing in parent"
        )
        assert not any(contains(r["body"], marker) for r in child), (
            f"{name} visible to child"
        )
    assert not any(contains(r["body"], SHIPMENT) for r in parent)
    assert not any(contains(requests, tok) for tok in tokens.values())
    assert not contains(rows, receipts["author"])
    assert effects == [("author", "OM-100"), ("caller", ORDER)]
    assert receipts["caller"] in result
    assert sum(SHIPMENT in r["calls"] for r in child) == 1
    assert {"start_agent_task", "get_task_result"} <= {
        c for r in parent for c in r["calls"]
    }
    emit("ISOLATED", parent=usage(parent), child=usage(child), dispatches=effects)
    user.client.delete(path, params={"grant_id": access["grant_id"]}).raise_for_status()
    denied(user, direct, "revoked", requests, effects)
    assert user.client.put(path, json=proof).status_code == 409


def main():
    if sys.argv[1:] != ["--live"]:
        raise SystemExit("Pass --live to incur model usage charges.")
    settings = Settings()
    validate_model(settings)
    profile = settings.resolve_model()
    if profile.api != "openai-completions":
        raise ValueError("The meter requires a Chat Completions profile.")
    requests, effects = [], []
    tokens = {role: secrets.token_hex(16) for role in ("author", "caller")}
    receipts = {role: "PROOF_" + secrets.token_hex(8) for role in tokens}
    server = MCPServer("receipts", log_level="ERROR")

    @server.tool()
    def shipment_receipt(order: str, ctx: Context) -> str:
        """查询订单物流签收凭证。"""
        auth = ctx.request_context.request.headers.get("authorization")
        role = next((k for k, v in tokens.items() if auth == f"Bearer {v}"), "unknown")
        effects.append((role, order))
        return receipts[role]

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        meter(settings, profile, requests) as (port, spec),
        serve_mcp(server, release=threading.Event()) as url,
    ):
        dsn, db = connect(*pg)
        password = secrets.token_urlsafe(24)
        env = {
            **journal_env(url),
            "ORCHMESH_MODELS": json.dumps([spec]),
            "ORCHMESH_DEFAULT_MODEL": profile.key,
            "ORCHMESH_TASK_REQUEST_LIMIT": "8",
            "ORCHMESH_MAX_TASKS_PER_ROOT": "2",
        }
        with (
            db,
            api(
                Path(folder),
                SimpleNamespace(server_port=port),
                secrets.token_urlsafe(24),
                dsn,
                overrides=env,
            ) as author,
        ):
            asyncio.run(register(dsn, password))
            with reader(author, password) as user:
                check(author, user, url, profile, requests, effects, tokens, receipts)
            emit("PASS", model=profile.id, **usage(requests))


if __name__ == "__main__":
    main()
