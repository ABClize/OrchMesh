"""Check native tool validation, authorization and replay using a disposable service."""

import json
import secrets
import tempfile
import threading
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database

CANARY = "private-argument-value-447"
INVALID = {
    "extra": {"unexpected": CANARY},
    "string": {"limit": "3"},
    "boolean": {"limit": True},
    "float": {"limit": 3.0},
}


def results(body):
    return {
        message["tool_call_id"]: message["content"]
        for message in body["messages"]
        if message["role"] == "tool"
    }


class Scenario:
    def __init__(self):
        self.read = threading.Event()
        self.release = threading.Event()
        self.draft = None

    def __call__(self, user, seen, body):
        user = user.rsplit("用户请求：\n", 1)[-1]
        if user == "replay":
            if "author" not in seen:
                return call("author", "load_capability", id="authoring")
            if "missing" not in seen:
                return call(
                    "missing",
                    "save_agent_draft",
                    id="00000000-0000-0000-0000-000000000000",
                    expected_revision=1,
                    description="Invalid edit",
                )
            if "first" not in seen:
                return call("first", "list_agent_drafts")
            if not self.read.is_set():
                self.read.set()
                assert self.release.wait(30)
                return {"content": "interrupted"}
            if "fresh" not in seen:
                return call("fresh", "list_agent_drafts")
            if "update" not in seen:
                return call(
                    "update",
                    "save_agent_draft",
                    id=self.draft,
                    expected_revision=json.loads(seen["fresh"])["agents"][0][
                        "revision"
                    ],
                    description="Changed",
                )
        elif user == "guess":
            if not seen:
                return call(
                    "hidden",
                    "save_agent_draft",
                    id=self.draft,
                    expected_revision=2,
                    instructions="Should never be saved.",
                )
        elif "author" not in seen:
            return call("author", "load_capability", id="authoring")
        elif "bad" not in seen:
            return call("bad", "find_skill", **INVALID[user])
        elif "good" not in seen:
            return call("good", "find_skill", query=" skill-creator ", limit=1)
        return {"content": "done"}


def run(data, model, admin, dsn):
    # Change the catalog after the read but before the model response commits.
    # A repeated read would leak the newly created draft into the old step.
    try:
        with api(data, model, admin, dsn) as app:
            cid, tid = app.start("replay", "replay")
            assert model.scenario.read.wait(20)
            draft = app("agents", name="Later", instructions="Trial only.", tools=[])
            model.scenario.draft = draft["id"]
            saved = results(model.requests[-1])
            assert "AGENT_DRAFT_NOT_FOUND" in saved["missing"]
            assert json.loads(saved["first"])["agents"] == []
    finally:
        model.scenario.release.set()
    with api(data, model, admin, dsn) as app:
        assert app.wait(cid, tid)["result"] == "done"
        assert len(model.requests) == 7
        assert results(model.requests[4]) == saved
        assert model.actions.count("author") == 1
        reply = results(model.requests[-1])
        fresh = json.loads(reply["fresh"])["agents"]
        assert [agent["id"] for agent in fresh] == [draft["id"]]
        assert json.loads(reply["update"])["draft_id"] == draft["id"]
        recorded = outcomes(app.get(f"tasks/{tid}/history")["events"])
        assert recorded == [
            ("author", False),
            ("missing", True),
            ("first", False),
            ("fresh", False),
            ("update", False),
        ], recorded
        (edited,) = app.get("agents?mine=true")
        assert edited["draft"] == {**draft["draft"], "description": "Changed"}
        print(
            "PASS replayed error and prior read, fresh read and authorized partial edit"
        )
        check_authoring(app, model, edited)
        for case in INVALID:
            check_correction(app, model, case)
        print(
            "PASS strict native arguments, redacted failures and successful corrections"
        )


def outcomes(events):
    return [
        (event["data"]["message"]["toolCallId"], event["data"]["message"]["isError"])
        for event in events
        if event["type"] == "tool/result"
    ]


def check_authoring(app, model, draft):
    cid, tid = app.start_trial(draft, "guess", "guess")
    assert app.wait(cid, tid)["result"] == "done"
    assert all(
        t["function"]["name"] != "save_agent_draft" for t in model.requests[-2]["tools"]
    )
    (unchanged,) = app.get("agents?mine=true")
    assert unchanged["draft"] == draft["draft"]
    assert "hidden" in results(model.requests[-1])
    assert outcomes(app.get(f"tasks/{tid}/history")["events"]) == [("hidden", True)]
    print("PASS draft trial cannot invoke a hidden authoring tool")


def check_correction(app, model, case):
    start = len(model.requests)
    cid, tid = app.start(case, case)
    assert app.wait(cid, tid)["result"] == "done"
    initial, loaded, retry, corrected = model.requests[start:]
    assert all(t["function"]["name"] != "find_skill" for t in initial["tools"])
    error = results(retry)["bad"]
    # The original model call remains in private replay history. Only the
    # feedback sent to the model and user-facing projections must redact it.
    assert error and CANARY not in error and "skill_marketplace" not in error
    reply = json.loads(results(corrected)["good"])
    assert reply["source"] == "skill_marketplace"
    assert reply["limit"] == 1 and reply["query"] == "skill-creator"
    events = app.get(f"tasks/{tid}/history")["events"]
    assert CANARY not in str(events)
    assert CANARY not in str(app.get(f"conversations/{cid}")["messages"])
    assert CANARY not in str(app.get(f"tasks/{tid}/effective-prompt"))
    recorded = outcomes(events)
    assert recorded == [
        ("author", False),
        ("bad", True),
        ("good", False),
    ], (case, recorded)
    arguments = {
        e["data"]["callId"]: e["data"]["arguments"]
        for e in events
        if e["type"] == "tool/call"
    }
    assert not arguments["bad"] and arguments["good"]["limit"] == 1
    functions = [t["function"] for t in loaded["tools"]]
    (find,) = (f for f in functions if f["name"] == "find_skill")
    limit = find["parameters"]["properties"]["limit"]
    assert limit["minimum"] == 1 and limit["maximum"] == 50


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Scenario()) as model,
    ):
        dsn, db = connect(*pg)
        db.close()
        run(Path(folder), model, secrets.token_urlsafe(24), dsn)
