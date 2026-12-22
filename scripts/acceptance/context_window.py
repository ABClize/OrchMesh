"""Compare model requests and saved history with an isolated local provider."""

import argparse
import json
import secrets
import tempfile
import threading
from pathlib import Path

from capabilities import compact, tools
from harness import api, call, chat_calls, model_server
from migration import ROOT
from postgres import connect, database
from runtime_recovery import ask, submit

PREFERENCE = "按偏好 PROFILE-4712 使用人民币。"
MARKER = "标记"
REQUIREMENT = "标记，报价采用未税价 731 元。"
OTHER = "标记，另一会话含税价 992 元。"
SKILL = "/skills/skill-creator/SKILL.md"


def metric(version, case, **data):
    print("METRIC", version, case, compact(data), flush=True)


def preference_roles(request):
    return [m["role"] for m in request["messages"] if "PROFILE-4712" in compact(m)]


def saved_preferences(db):
    # The DB contains only this run's synthetic messages. Check the actual
    # Harness log, including instructions and private message metadata.
    row = db.execute(
        """SELECT count(*) AS total,
            count(*) FILTER (WHERE strpos(message, %s) > 0) AS hits
            FROM orchmesh_ai_conv_messages""",
        ("PROFILE-4712",),
    ).fetchone()
    assert row and row["total"] > 0
    return row["hits"]


def set_memory(app, enabled):
    response = app.client.put("memory-settings", json={"enabled": enabled})
    response.raise_for_status()
    assert app.get("memory-settings") == {"enabled": enabled}


class Scenario:
    def __init__(self):
        self.phase = "pause"
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, user, seen, body):
        if self.phase == "pause" and "city" not in seen:
            return ask("city")
        if self.phase == "switch" and "switch" not in seen:
            self.started.set()
            assert self.release.wait(30)
            return call("switch", "read", path=SKILL, limit=3)
        if self.phase.startswith("read-") and self.phase not in seen:
            return call(self.phase, "read", path=SKILL, limit=200)
        if (
            self.phase == "recall"
            and "lookup" not in seen
            and "search_history" in tools(body)
        ):
            return call("lookup", "search_history", query=MARKER)
        return {"content": "OK"}


def check_preferences(service, db, model, version):
    with service() as app:
        app("context/memory", content=PREFERENCE)
        cid, tid = app.start("请确认城市", "pause")
        action_field = "actions" if version == "current" else "questions"
        (question,) = app.wait(cid, tid, "waiting")[action_field]
        (first,) = model.requests
        before = preference_roles(first)
        stored = saved_preferences(db)
        metric(version, "preference", roles=before, saved_messages=stored)
        if version == "current":
            assert before == ["user"] and stored == 0
            users = [m for m in first["messages"] if m["role"] == "user"]
            assert "请确认城市" in compact(users[-1])
            assert compact(users).count(PREFERENCE) == 1
            assert "orchmesh.preferences" in compact(users)
        set_memory(app, False)

    # The service was killed while waiting for the answer.
    with service() as app:
        assert app.wait(cid, tid, "waiting")[action_field] == [question]
        assert submit(app, tid, question, "East", baseline=version != "current") == 200
        assert app.wait(cid, tid)["result"] == "OK"
        assert len(model.requests) == 2
        resumed = preference_roles(model.requests[-1])
        assert "East" in compact(model.requests[-1]["messages"])

        set_memory(app, True)
        scenario = model.scenario
        scenario.phase = "switch"
        try:
            _, follow = app.start("请查阅技能", "switch", cid)
            assert scenario.started.wait(30)
            # Disable memory over real HTTP before the provider emits the tool
            # call. The next request is in this same Agent.run, without a pause.
            set_memory(app, False)
        finally:
            scenario.release.set()
        assert app.wait(cid, follow)["result"] == "OK"
        initial, following = model.requests[2:]
        roles = [preference_roles(row) for row in (initial, following)]
        assert any(m.get("tool_call_id") == "switch" for m in following["messages"])
        persisted = saved_preferences(db)
        metric(
            version,
            "revocation",
            resumed=resumed,
            same_run=roles,
            saved_messages=persisted,
        )
        if version == "current":
            users = [m for m in initial["messages"] if m["role"] == "user"]
            assert PREFERENCE in compact(users)
            assert "orchmesh.preferences" in compact(users)
            assert "请查阅技能" in compact(users[-1])
            assert not resumed and roles == [["user"], []] and not persisted
            assert PREFERENCE not in compact(
                app.get(f"conversations/{cid}")["messages"]
            )


def read_history(app, model, version):
    start = len(model.requests)
    results = {}
    cid = None
    for index in range(5):
        key = f"read-{index}"
        model.scenario.phase = key
        cid, tid = app.start(f"查阅技能 {index}", key, cid)
        assert app.wait(cid, tid)["result"] == "OK"
        (current,) = [
            m for m in model.requests[-1]["messages"] if m.get("tool_call_id") == key
        ]
        results[key] = current["content"]
    model.scenario.phase = "finish"
    _, tid = app.start("谢谢", "finish", cid)
    assert app.wait(cid, tid)["result"] == "OK"
    rows = model.requests[start:]
    assert len(rows) == 11
    sizes = [
        len(compact({name: r[name] for name in ("messages", "tools")}).encode())
        for r in rows
    ]
    prior_reads = [sum(m["role"] == "tool" for m in r["messages"]) for r in rows[::2]]
    saved = app.get(f"conversations/{cid}")["messages"]
    if version == "current":
        calls = chat_calls(saved)
        assert len(calls) == len(results)
        originals = {p["toolCallId"]: p["result"] for p in calls}
    else:
        originals = {
            m["toolCallId"]: m["content"][0]["text"]
            for m in saved
            if m["role"] == "toolResult"
        }
    assert originals.keys() == results.keys()
    assert all(len(text) > 10000 for text in originals.values())
    metric(
        version,
        "history",
        requests=len(rows),
        input_bytes=sizes,
        total_input_bytes=sum(sizes),
        previous_reads=prior_reads,
        received_chars=list(map(len, results.values())),
        saved_chars=list(map(len, originals.values())),
        saved=len(saved),
    )
    if version == "current":
        for key, result in results.items():
            preview = json.loads(result)
            assert preview["read"] == "read_tool_result" and preview["ref"]
            assert preview["chars"] == len(originals[key])
            head, tail = preview["preview"].split("\n…\n")
            assert head and tail and len(result) < 3000
            assert originals[key].startswith(head) and originals[key].endswith(tail)
        assert not any(prior_reads)
        assert all(f"查阅技能 {i}" in compact(rows[-1]["messages"]) for i in range(5))
        assert SKILL not in compact(rows[-1]["messages"])
    return sum(sizes)


def recall(app, model, version):
    model.scenario.phase = "seed"
    other = app.start(OTHER, "other")
    assert app.wait(*other)["result"] == "OK"
    cid = None
    prompts = [
        "核对一张订单",
        "前文" * 500 + REQUIREMENT + "后文" * 500,
        *(f"第 {i} 段 " + "a brief history. " * 1000 for i in range(5)),
    ]
    for index, prompt in enumerate(prompts):
        cid, tid = app.start(prompt, f"seed-{index}", cid)
        assert app.wait(cid, tid)["result"] == "OK"
    start = len(model.requests)
    model.scenario.phase = "recall"
    _, tid = app.start("找回早先约定的报价规则", "recall", cid)
    assert app.wait(cid, tid)["result"] == "OK"
    rows = model.requests[start:]
    initial = compact(rows[0]["messages"])
    if version == "current":
        assert REQUIREMENT in initial and "orchmesh.evidence" in initial
        assert REQUIREMENT not in compact(rows[0].get("tools", []))
    else:
        assert REQUIREMENT not in initial
    assert "992 元" not in compact(rows)
    assert REQUIREMENT in compact(app.get(f"conversations/{cid}")["messages"])
    projection = app.get(f"tasks/{tid}/effective-prompt")["snapshot"]["input"]
    assert projection["omitted_messages"] >= 4
    matches = [
        m["content"] for m in rows[-1]["messages"] if m.get("tool_call_id") == "lookup"
    ]
    metric(
        version,
        "recall",
        omitted=projection["omitted_messages"],
        requests=len(rows),
        available="search_history" in tools(rows[0]),
        recovered=REQUIREMENT in compact(matches),
        automatic=REQUIREMENT in initial,
        unrelated="992 元" in compact(rows),
    )
    if version == "current":
        assert len(rows) == 2 and len(matches) == 1
        assert REQUIREMENT in matches[0] and len(matches[0]) < 2000
    else:
        assert "search_history" not in tools(rows[0])


def run(checkout, version):
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        dsn, db = connect(*pg)
        password = secrets.token_urlsafe(24)
        profile = {
            "key": "default",
            "name": "Local",
            "id": "local-model",
            "api_key": "local-only",
            "base_url": f"http://127.0.0.1:{model.server_port}/v1",
            "context_window": 16384,
        }

        def service():
            return api(
                Path(folder),
                model,
                password,
                dsn,
                checkout=checkout,
                overrides={
                    "ORCHMESH_MODELS": compact([profile]),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )

        with db:
            check_preferences(service, db, model, version)
            with service() as app:
                total = read_history(app, model, version)
                recall(app, model, version)
    print("PASS", version, flush=True)
    return total


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--baseline", type=Path, help="Also run an exported v2.6 checkout"
    )
    args = parser.parse_args()
    before = run(args.baseline.resolve(), "v2.6") if args.baseline else None
    after = run(ROOT, "current")
    if before is not None:
        assert after < before
