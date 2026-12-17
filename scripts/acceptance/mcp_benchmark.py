"""Opt-in paired trials with the configured model and a disposable local MCP server."""

import argparse
import asyncio
import json
import os
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from statistics import median

from orchmesh.config import Settings

PROMPT = "请通过工具查询运单 SHIP-4287 的验证回执码，只回复回执码原文。"
MODES = ("eager", "on-demand")


@asynccontextmanager
async def node(path, *args, env):
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(path),
        *args,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=16 * 1024 * 1024,
    )
    try:
        yield proc
    finally:
        if proc.returncode is None:
            proc.kill()
        await proc.wait()


async def trial(settings, model, size, mode, root):
    runtime = settings.runtime_dir
    env = {"PATH": os.environ["PATH"], "HOME": root}
    async with node(
        Path(__file__).with_name("mcp-catalog.mjs"), str(runtime), str(size), env=env
    ) as service:
        info = json.loads(await service.stdout.readline())
        assert info["size"] == size
        calls = []

        async def observe():
            async for line in service.stdout:
                calls.append((json.loads(line)["correct"], time.monotonic()))

        reader = asyncio.create_task(observe())
        proxy = settings.http_proxy.get_secret_value()
        if proxy:
            env.update(
                HTTP_PROXY=proxy, HTTPS_PROXY=proxy, NO_PROXY="localhost,127.0.0.1,::1"
            )
        config = {
            "root": root,
            "task": "benchmark",
            "sessionId": "benchmark",
            "version": "benchmark",
            "prompt": PROMPT,
            "promptParts": [],
            "tools": [],
            "web": False,
            "model": model.snapshot("default"),
            "reasoning": "default",
            "key": model.api_key.get_secret_value(),
            "mcps": [
                {
                    "serverName": "catalog",
                    "transport": "streamable-http",
                    "toolLoading": mode,
                    "url": info["url"],
                }
            ],
        }
        usage, tools = [], []
        final, phase = "", None
        start = time.monotonic()
        try:
            async with node(runtime / "task-worker.mjs", env=env) as worker:

                def send(data):
                    worker.stdin.write((json.dumps(data) + "\n").encode())

                send({"config": config})
                async for line in worker.stdout:
                    packet = json.loads(line)
                    kind = packet["type"]
                    if kind == "scope":
                        send({"id": packet["id"], "result": True})
                    if kind == "tool":
                        raise RuntimeError("unexpected platform tool")
                    if kind == "result":
                        phase = packet["phase"]
                        break
                    if kind != "event":
                        continue
                    event = packet["event"]
                    data = event["data"]
                    if event["type"] == "tool/call":
                        tools.append(data["name"])
                        if len(tools) > 5:
                            raise RuntimeError("tool limit")
                    if event["type"] in ("assistant/message", "assistant/attempt"):
                        usage.append(data.get("usage") or {})
                        final = "".join(
                            part.get("text", "")
                            for part in data.get("message", {}).get("content", [])
                            if part.get("type") == "text"
                        )
                        if len(usage) > 5:
                            raise RuntimeError("model limit")
                duration = time.monotonic() - start
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        success = (
            phase == "completed"
            and [ok for ok, _ in calls] == [True]
            and final.strip() == info["receipt"]
        )
        return dict(
            ok=success,
            phase=phase,
            tools=tools,
            seconds=round(duration, 3),
            first=next((round(t - start, 3) for correct, t in calls if correct), None),
            usage=usage,
        )


def stats(row):
    usage = row["usage"]
    if not usage or not all(u.get("totalTokens") for u in usage):
        return None
    return {
        "model_calls": len(usage),
        "first_input": usage[0]["totalTokens"] - usage[0]["outputTokens"],
        "input": sum(u["inputTokens"] for u in usage),
        "cached_read": sum(u.get("cacheReadTokens", 0) for u in usage),
        "cached_write": sum(u.get("cacheWriteTokens", 0) for u in usage),
        "output": sum(u["outputTokens"] for u in usage),
        "total": sum(u["totalTokens"] for u in usage),
        "first_s": row["first"],
        "elapsed_s": row["seconds"],
    }


def summarize(rows):
    for mode in MODES:
        group = [r for r in rows if r["mode"] == mode]
        good = [r for r in group if r["ok"]]
        measured = [stats(r) for r in good if r["usage"]]
        measured = [r for r in measured if r is not None]
        summary = {
            "size": group[0]["size"],
            "mode": mode,
            "success": len(good),
            "trials": len(group),
            "measured": len(measured),
            "medians": {
                k: round(median(r[k] for r in measured), 4) for k in measured[0]
            }
            if measured
            else {},
        }
        print(json.dumps(summary), flush=True)


async def run(rounds, sizes, key):
    settings = Settings()
    model = settings.resolve_model(key)
    if not model.api_key.get_secret_value():
        raise RuntimeError("Missing model credential")
    print(json.dumps({"model": model.id, "rounds": rounds}), flush=True)
    passed = True
    for size in sizes:
        rows = []
        for i in range(rounds):
            for mode in MODES if i % 2 == 0 else reversed(MODES):
                with tempfile.TemporaryDirectory() as root:
                    try:
                        async with asyncio.timeout(90):
                            result = await trial(settings, model, size, mode, root)
                    except (TimeoutError, RuntimeError, json.JSONDecodeError) as error:
                        result = dict(ok=False, phase=type(error).__name__, usage=[])
                row = dict(size=size, mode=mode, pair=i + 1, **result)
                rows.append(row)
                print(json.dumps(row), flush=True)
                if not result["ok"] or stats(row) is None:
                    passed = False
            if not any(r["ok"] for r in rows[-2:]):
                summarize(rows)
                raise SystemExit(
                    "Both trials failed. Stopping before further requests."
                )
        summarize(rows)
    if not passed:
        raise SystemExit("Some trials failed or did not report usage.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=6, choices=range(1, 11))
    parser.add_argument(
        "--sizes", type=int, choices=(1, 30), nargs="+", default=[1, 30]
    )
    parser.add_argument("--model")
    args = parser.parse_args()
    asyncio.run(run(args.rounds, args.sizes, args.model))
