"""Opt-in paid validation. Synthetic prompts and local MCP fixture only."""

import json
import secrets
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from harness import api
from mcp_recovery import configure, journal
from postgres import connect, database

from orchmesh.config import Settings


def route():
    settings = Settings()
    profile = settings.resolve_model()
    safe = profile.model_dump(mode="json", exclude={"api_key"})
    return profile, {
        "ORCHMESH_MODELS": json.dumps(
            [{**safe, "api_key": profile.api_key.get_secret_value()}]
        ),
        "ORCHMESH_DEFAULT_MODEL": profile.key,
        "ORCHMESH_HTTP_PROXY": settings.http_proxy.get_secret_value(),
    }


def run(app, profile, mode, effects, marker):
    cid = app("conversations")["id"]
    if "off" in profile.effort_ids:
        app.client.put(
            f"conversations/{cid}/reasoning", json={"reasoning": "off"}
        ).raise_for_status()
    prompt = (
        "[OrchMesh 验收] 帮我从已连接的物流系统里查一下订单 OM-701 的签收凭证。"
        "请实际查询一次，不要使用网页。"
        "只回答工具返回的完整凭证字符串。"
    )
    start = time.monotonic()
    first = len(effects)
    _, tid = app.start(prompt, mode, cid)
    summary = app.wait(cid, tid, seconds=120)
    messages = app.get(f"tasks/{tid}")["messages"]
    calls = [
        part["name"]
        for m in messages
        if m["role"] == "assistant"
        for part in m["content"]
        if part["type"] == "toolCall"
    ]
    counts = [m["usage"]["inputTokens"] for m in messages if "usage" in m]
    print(
        "MEASURE",
        json.dumps(
            {
                "mode": mode,
                "model": profile.id,
                "requests": len(counts),
                "input": counts,
                "total_input": sum(counts),
                "tools": calls,
                "dispatches": len(effects) - first,
                "elapsed_sec": round(time.monotonic() - start, 1),
            }
        ),
        flush=True,
    )
    assert effects[first:] == ["OM-701"] and marker in summary["result"]
    assert "mcp__journal__shipment_receipt" in calls
    assert ("search_tools" in calls) == (mode == "on-demand")
    return counts


def main():
    if sys.argv[1:] not in (["--live"], ["--live", "--large"]):
        raise SystemExit(
            "Pass --live to use the configured model and incur usage charges."
        )
    profile, env = route()
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        journal(99 if "--large" in sys.argv else 24) as remote,
    ):
        url, effects, _, marker = remote
        env["ORCHMESH_MCP_TRUSTED_ORIGINS"] = json.dumps([url.rsplit("/", 1)[0]])
        dsn, db = connect(*pg)
        with (
            db,
            api(
                Path(folder),
                SimpleNamespace(server_port=0),
                secrets.token_urlsafe(20),
                dsn,
                overrides=env,
            ) as app,
        ):
            dest = configure(app, url, "eager")
            eager = run(app, profile, "eager", effects, marker)
            app.client.put(
                f"mcp/{dest}",
                json={"name": "journal", "url": url, "tool_loading": "on-demand"},
            ).raise_for_status()
            # Keep the same probe information available in both editors. The
            # request itself names neither the server nor the tool to discover.
            assert app(f"mcp/{dest}/probe", id=dest)["ok"]
            demand = run(app, profile, "on-demand", effects, marker)
            if eager[0] and demand[0]:
                assert demand[0] < eager[0]
            print("PASS two real model conversations and two verified MCP effects")


if __name__ == "__main__":
    main()
