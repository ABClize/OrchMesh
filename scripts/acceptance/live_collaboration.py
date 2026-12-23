"""Paid opt-in end-to-end check with synthetic data, a real model and local gVisor."""

import secrets
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from harness import api
from live_model import route
from platform_recovery import identities
from postgres import connect, database, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path


def calls(app, tid):
    return [
        part["name"]
        for message in app.get(f"tasks/{tid}")["messages"]
        if message["role"] == "assistant"
        for part in message["content"]
        if part["type"] == "toolCall"
    ]


def check(data, pg, profile, env):
    admin = secrets.token_urlsafe(20)
    model = SimpleNamespace(server_port=0)
    dsn, db = connect(*pg)

    with db, api(data, model, admin, dsn, overrides=env) as app:
        draft = app(
            "agents",
            name="编号核对员",
            description="接收本次验收任务并向用户核对编号。",
            instructions=(
                "收到试运行的消息时只回复 READY。"
                "正式任务必须调用 ask_user_question 一次，向用户询问验收编号。"
                "只提一个问题，标题为编号，两个选项为测试A和测试B，允许自填。"
                "收到回答后仅输出用户原样填写的编号，保留大小写。"
            ),
            tools=[],
        )
        agent = draft["id"]
        trial = app.start_trial(draft, "[OrchMesh 验收] 试运行，只回复 READY。")
        assert "READY" in app.wait(*trial, seconds=120)["result"]
        app.publish(agent, trial[1])
        cid = app("conversations")["id"]
        if "off" in profile.effort_ids:
            app.client.put(
                f"conversations/{cid}/reasoning", json={"reasoning": "off"}
            ).raise_for_status()
        _, root = app.start(
            "[OrchMesh 验收] 按顺序完成正式任务。"
            f"先调用 start_agent_task，agent_id={agent}，"
            "delivery=report，task 为「正式任务，请提问核对并返回用户填写的验收编号」。"
            "拿到任务号后直接用 get_task_result 等待并领取编号，"
            "你不要自行提问。然后调用 run_command，在 /workspace 用 python3 "
            "将编号原样写入 report.txt，无其他字符。"
            "最后调用 present 交付此文件并回复完整编号。不要使用网页。",
            "live-collaboration",
            cid,
        )
        app.wait(cid, root, "waiting", seconds=120)
        rows = app.tasks(cid)
        assert len(rows) == 2
        child = next(row["id"] for row in rows if row["parent_id"] == root)
        pending = app.wait(cid, child, "waiting", seconds=120)
        question = pending["actions"][0]
        before = identities(db, root)
        assert all(row["status"] == "PENDING" for row in before)
        print(
            "PASS real delegation and child question. Killing the worker.", flush=True
        )

    # Issue the challenge after the crash so a model cannot recover it from its prompt.
    marker = "OM-" + secrets.token_hex(6)
    dsn, db = connect(*pg)
    with db, api(data, model, admin, dsn, overrides=env) as app:

        def reclaimed():
            tasks = identities(db, root)
            if len(tasks) == 2 and all(t["recovery_attempts"] >= 2 for t in tasks):
                return tasks

        resumed = until(reclaimed, "DBOS takeover")
        for old, new in zip(before, resumed, strict=True):
            assert {**old, "recovery_attempts": 2} == new
        assert app.wait(cid, child, "waiting")["actions"] == [question]
        app(
            f"tasks/{child}/answers",
            pause_id=question["pause_id"],
            call_id=question["call_id"],
            answer={
                "kind": "question",
                "answers": [{"id": question["questions"][0]["id"], "custom": marker}],
            },
        )
        assert marker in app.wait(cid, child, seconds=120)["result"]
        assert calls(app, child) == ["ask_user_question"]
        result = app.wait(cid, root, seconds=180)
        actions = calls(app, root)
        print("Real parent used", ", ".join(actions), flush=True)
        assert len(app.tasks(cid)) == 2 and marker in result["result"]
        assert actions.count("start_agent_task") == 1
        assert actions.count("get_task_result") == 1 and "wait_for_tasks" not in actions
        assert {"run_command", "present"} <= set(actions)
        assert len(result["artifacts"]) == 1
        file = result["artifacts"][0]
        res = app.client.get("workspace/file", params={"path": file["path"]})
        res.raise_for_status()
        assert res.content.decode().strip() == marker
        active = guest(db, root)
        assert not db.execute(
            "SELECT 1 FROM sandbox_binding WHERE task_id=%s", (child,)
        ).fetchall()
        print("PASS resumed real tasks, verified delivery and guest exit", flush=True)

        _, follow = app.start(
            "[OrchMesh 验收] 请调用 read 读取 /workspace/report.txt，按文件原文回答，"
            "不要依据对话推断，勿再委派。",
            "follow-up",
            cid,
        )
        assert marker in app.wait(cid, follow, seconds=120)["result"]
        assert "read" in calls(app, follow)
        assert active["instance_id"] != guest(db, follow)["instance_id"]
        print("PASS real follow-up restored the file in a fresh guest", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] != ["--live"]:
        raise SystemExit(
            "Pass --live to use the configured model and incur usage charges."
        )
    profile, env = route()
    env.update(
        ORCHMESH_SANDBOX_IMAGE_DIR=str(image_path(Settings())),
        ORCHMESH_SANDBOX_DEPENDENCY_HOSTS="[]",
        ORCHMESH_TASK_REQUEST_LIMIT="12",
        ORCHMESH_MAX_TASKS_PER_ROOT="2",
    )
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        check(Path(folder), pg, profile, env)
