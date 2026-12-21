"""Exercise creation as tool calls, then user-bound trial and publication actions.

Run from a disposable export. Only loopback HTTP and synthetic data.
"""

import asyncio
import json
import secrets
import sys
import tempfile
from pathlib import Path
from threading import Event

from context_service import (
    api,
    connect,
    database,
    docker,
    dump,
    model_server,
    register,
    sign_in,
    tool_names,
)
from context_service import (
    call as harness_call,
)
from psycopg.rows import dict_row

LAB = "--chat" in sys.argv
CREATE = "帮我建个只核对订单金额的智能体，不用上网或执行代码。"
EDIT = "金额规则改为含税价，只报告差额。"
RETRY = "重新读当前草稿，只修改计价规则，保留编辑页改动。"
TRY = "订单含税 120 元，已支付 100 元，差多少？"
WORD = "确认发布"
DRAFT = {
    "name": "金额核对",
    "description": "核对订单差额",
    "instructions": "只按未税价核对，输出差额。",
    "tools": [],
}
OTHERS = "PRIVATE_OTHER_DRAFT"
PRIV = "SYNTHETIC_GLOBAL_MEMORY"
SECRET = "author-only.txt"
REVISED = "按含税价核对，只输出差额。不做四舍五入。"


def call(key, tool, **args):
    response = harness_call(key, tool)
    response["tool_calls"][0]["function"]["arguments"] = json.dumps(args)
    return response


class Writer:
    def __init__(self):
        self.ready, self.go = Event(), Event()
        self.captures = {}
        self.aid = None

    def __call__(self, user, seen, body):
        if TRY in user:
            self.captures["trial"] = body
            return {"content": "差额 20 元"}
        if user == "正式核对":
            self.captures["live"] = body
            return {"content": "正式结果"}
        if WORD in user:
            self.captures["free"] = body
            return {"content": "请在试跑结果上确认"}
        if RETRY in user or EDIT in user:
            editing = RETRY not in user
            key = "edit" if editing else "retry"
            if key + "list" not in seen:
                return call(key + "list", "list_agent_drafts")
            listing = json.loads(seen[key + "list"])["agents"]
            self.captures[key + "list"] = listing
            draft = next(a for a in listing if a["id"] == self.aid)
            if LAB:
                if key + "one" not in seen:
                    return call(key + "one", "list_agent_drafts", id=self.aid)
                draft = json.loads(seen[key + "one"])["agents"][0]
                self.captures[key + "one"] = draft
            if key not in seen:
                if editing:
                    self.ready.set()
                    if not self.go.wait(14):
                        return {"content": "同步超时"}
                extra = {"expected_revision": draft["revision"]} if LAB else {}
                return call(
                    key,
                    "save_agent_draft",
                    id=self.aid,
                    instructions="只按含税价核对，输出差额。" if editing else REVISED,
                    **extra,
                )
            self.captures[key] = json.loads(seen[key])
            return {"content": "已处理修改"}
        self.captures["author"] = body
        if "read-create" not in seen:
            return call("read-create", "read", path="/skills/agent-creator/SKILL.md")
        self.captures["read"] = seen["read-create"]
        if "clarify" not in seen:
            return call(
                "clarify",
                "ask_user_question",
                questions=[
                    {
                        "header": "计价方式",
                        "question": "使用含税价还是未税价？",
                        "options": [{"label": "未税价"}, {"label": "含税价"}],
                    }
                ],
            )
        self.captures["answer"] = seen["clarify"]
        if "bad" not in seen:
            return call("bad", "save_agent_draft", name="缺少职责")
        self.captures["bad"] = seen["bad"]
        if "create" not in seen:
            return call("create", "save_agent_draft", **DRAFT)
        self.captures["save"] = json.loads(seen["create"])
        return {"content": "草稿已保存"}


def run(pg, folder, model):
    sc = model.scenario
    e = sc.captures
    secret, other = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn) as owner:
        asyncio.run(register(dsn, other))
        owner("context/memory", content=PRIV)
        owner("agents", **{**DRAFT, "name": "另一个", "instructions": OTHERS})
        cid = owner("conversations")["id"]
        owner.client.post(
            f"conversations/{cid}/inputs",
            files={"file": (SECRET, b"DATA", "text/plain")},
        ).raise_for_status()
        _, tid = owner.start(CREATE, "creator", cid)
        q = owner.wait(cid, tid, "waiting")["questions"][0]
        assert "创建专用智能体" in e["read"]
        assert "save_agent_draft" in tool_names(e["author"])
        assert all(
            x in dump(e["author"]) for x in (PRIV, SECRET, "/skills/agent-creator/")
        )
        assert not any(
            n in tool_names(e["author"]) for n in ("publish_agent", "start_agent_trial")
        )
        assert len(owner.get("agents?mine=true")) == 1
        print("PASS default assistant + Skill + pending question before saving")
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with db, api(folder, model, secret, dsn) as owner, sign_in(owner, other) as reader:
        assert owner.wait(cid, tid, "waiting")["questions"] == [q]
        owner(
            f"tasks/{tid}/answers",
            pause_id=q["pauseId"],
            call_id=q["callId"],
            answer={"answers": [{"id": "计价方式", "custom": "未税价"}]},
        )
        assert owner.wait(cid, tid)["result"] == "草稿已保存"
        assert "未税价" in e["answer"] and "INVALID" in e["bad"]
        card = e["save"]
        assert card["kind"] == "orchmesh.agent-draft"
        aid = sc.aid = card["draft_id"]
        assert owner.start(CREATE, "creator", cid)[1] == tid
        assert len(owner.get("agents?mine=true")) == 2
        with db.cursor(row_factory=dict_row) as cursor:
            result = cursor.execute(
                "SELECT receipt FROM task_operation "
                "WHERE task_id=%s AND tool='save_agent_draft'",
                (tid,),
            ).fetchall()
        assert len(result) == 1 and result[0]["receipt"]["result"] == card
        assert not owner.get(f"agents/{aid}")["published_version"]
        assert not reader.get("agents")
        print("PASS restart + answer + corrected arguments + one draft receipt")
        _, change = owner.start(EDIT, "racing", cid)
        try:
            assert sc.ready.wait(15), "model did not read the draft"
            cfg = owner.get(f"agents/{aid}")
            params = {"expected_revision": cfg["revision"]} if LAB else {}
            updated = {
                **cfg["draft"],
                "instructions": "只按未税价核对，不做四舍五入。",
                "description": "人工修改",
            }
            owner.client.put(
                f"agents/{aid}", json=updated, params=params
            ).raise_for_status()
        finally:
            sc.go.set()
        owner.wait(cid, change)
        current = owner.get(f"agents/{aid}")["draft"]
        assert (OTHERS in dump(e["editlist"])) == (not LAB)
        assert (current == updated) == LAB
        if LAB:
            assert e["edit"]["error"] == "DRAFT_CHANGED"
            assert OTHERS not in dump(e["editone"])
            assert (
                owner.client.put(f"agents/{aid}", json=DRAFT, params=params).status_code
                == 409
            )
        else:
            assert current["instructions"] == "只按含税价核对，输出差额。"
        owner.wait(*owner.start(RETRY, "reread", cid))
        info = owner.get(f"agents/{aid}")
        assert info["draft"] == {**updated, "instructions": REVISED}
        assert not info["published_version"]
        print(
            "PASS other draft text in list",
            OTHERS in dump(e["editlist"]),
            "stale edit rejected",
            LAB,
        )
        run_trial(owner, reader, aid, card, info, e, cid)


def run_trial(owner, reader, aid, card, info, e, cid):
    endpoint = f"agents/{aid}/trials"
    body, result = {}, {}
    if LAB:
        body = {
            "expected_revision": info["revision"],
            "request_id": "ff855c0c-6b79-4fa0-9616-912e9f5eb3a6",
            "text": TRY,
        }
        assert reader.client.post(endpoint, json=body).status_code == 404
        assert (
            owner.client.post(
                endpoint, json={**body, "expected_revision": card["revision"]}
            ).status_code
            == 409
        )
        result = owner(endpoint, **body)
        tc, job = result["conversation_id"], result["task_id"]
        assert owner(endpoint, **body)["task_id"] == job
        assert (
            owner.client.post(endpoint, json={**body, "text": "其他例子"}).status_code
            == 409
        )
        assert result["revision"] > info["revision"]
    else:
        tc, job = owner.start(TRY, "trial-first", agent_id="draft:" + aid)
    assert tc != cid
    assert owner.wait(tc, job)["result"] == "差额 20 元"
    body_seen = e["trial"]
    assert REVISED in dump(body_seen)
    assert all(key not in dump(body_seen) for key in (CREATE, OTHERS, SECRET))
    assert not {
        "save_agent_draft",
        "list_agent_drafts",
        "save_skill_draft",
    } & tool_names(body_seen)
    assert (PRIV in dump(body_seen)) == (not LAB)
    assert ("remember_preference" in tool_names(body_seen)) == (not LAB)
    print("PASS isolated trial, visible global memory and memory write", not LAB)
    owner.wait(*owner.start(WORD, "free-text", cid))
    assert not reader.get("agents")
    assert not owner.get(f"agents/{aid}")["published_version"]
    assert not any(name for name in tool_names(e["free"]) if "publish" in name)
    print("PASS ordinary chat text does not publish")
    data = {"confirm": True}
    publish = f"agents/{aid}/publish"
    if LAB:
        data.update(expected_revision=result["revision"], trial_task_id=job)
        assert (
            owner.client.post(publish, json={**data, "confirm": "true"}).status_code
            == 422
        )
        assert (
            owner.client.post(
                publish, json={**data, "expected_revision": info["revision"]}
            ).status_code
            == 409
        )
        assert reader.client.post(publish, json=data).status_code == 404
    live = owner(publish, **data)
    if LAB:
        assert live["published_version"] == result["version_id"]
        assert owner(publish, **data)["published_version"] == result["version_id"]
        assert owner(endpoint, **body)["task_id"] == job
    assert reader.get("agents")[0]["id"] == aid
    assert (
        reader.wait(*reader.start("正式核对", "live", agent_id=aid))["result"]
        == "正式结果"
    )
    assert REVISED in dump(e["live"])
    assert not {"save_agent_draft", "list_agent_drafts"} & tool_names(e["live"])
    assert all(x not in dump(e["live"]) for x in (PRIV, SECRET, CREATE, TRY))
    print(
        "PASS account-bound publication + independent consumer, promoted same version",
        LAB,
    )


if __name__ == "__main__":
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Writer()) as model,
    ):
        run(pg, Path(folder), model)
