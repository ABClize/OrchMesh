"""Verify explicit collection into a live sandbox, later tasks and historical forks."""

import json
import re
import secrets
import shlex
import tempfile
import threading
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path


class Delivery:
    agent = None
    path = None
    allowed: str
    private: str

    def __init__(self):
        self.occupied = threading.Event()
        self.release = threading.Event()

    def __call__(self, user, seen, body):
        names = {tool["function"]["name"] for tool in body["tools"]}
        if "SAVE_BASE" in user:
            if "run_command" not in names:
                return call("files", "load_capability", id="workspace")
            if "CHECK_BASE" in user:
                if "resume" not in seen:
                    return call(
                        "resume",
                        "run_command",
                        command="test ! -e pending && cat keep.txt",
                    )
                assert "stable-file" in seen["resume"], seen
                return {"content": "restored"}
            if "INTERRUPT" in user:
                if "mounted" not in seen:
                    return call(
                        "mounted",
                        "run_command",
                        command="cat /skills/revocation-check/SKILL.md",
                    )
                assert "REVOKE_ME" in seen["mounted"], seen
                return call(
                    "blocked-command",
                    "run_command",
                    command="echo changed > keep.txt; touch pending; sleep 90",
                    timeout=120,
                )
            if "baseline" not in seen:
                return call(
                    "baseline", "run_command", command="echo stable-file > keep.txt"
                )
            return {"content": "saved"}
        if user.endswith("previous slot output"):
            assert "orchmesh.evidence" in user and "slot-ready" in user
            match = re.search(r'"ref":"([a-f0-9]{24})"', user)
            assert match and "read_tool_result" in names
            if "receipt" not in seen:
                return call("receipt", "read_tool_result", ref=match[1])
            page = json.loads(seen["receipt"])
            assert page["history"] and page["source"] == "run_command"
            assert "slot-ready" in page["text"]
            return {"content": "recalled"}
        if user in ("occupy", "blocked", "next-slot") or "CALCULATE" in user:
            if "workspace" not in seen:
                return call("workspace", "load_capability", id="workspace")
            assert "run_command" in names
        if user in ("occupy", "blocked", "next-slot"):
            if "capacity" not in seen:
                return call("capacity", "run_command", command="echo slot-ready")
            assert "slot-ready" in seen["capacity"]
            if user == "occupy":
                self.occupied.set()
                assert self.release.wait(50)
            return {"content": "executed"}
        if user == "chat":
            return {"content": "independent"}
        if "TRIAL" in user:
            return {"content": "READY"}
        if "CHECK_PRIVATE_SCOPE" in user:
            assert self.allowed in user and self.private not in str(body)
            assert "cost.txt" not in str(body)
            if "workspace" not in seen:
                return call("workspace", "load_capability", id="workspace")
            if "check-files" not in seen:
                return call(
                    "check-files",
                    "run_command",
                    command=(
                        'test "$(ls -A /inputs)" = '
                        + shlex.quote(self.allowed)
                        + f" && cat /inputs/{self.allowed}/quote.txt"
                    ),
                )
            assert "approved-quote" in seen["check-files"]
            return {"content": "selected only"}
        if "DELEGATE_FILES" in user:
            assert self.allowed in user and self.private in user
            if "collaboration" not in seen:
                return call("collaboration", "load_capability", id="collaboration")
            if "delegate-files" not in seen:
                return call(
                    "delegate-files",
                    "start_agent_task",
                    agent_id=self.agent,
                    task="CHECK_PRIVATE_SCOPE",
                    delivery="report",
                    input_ids=[self.allowed],
                )
            if "collect-files" not in seen:
                return call(
                    "collect-files",
                    "get_task_result",
                    task_id=json.loads(seen["delegate-files"])["task_id"],
                )
            assert "selected only" in seen["collect-files"]
            return {"content": "scope confirmed"}
        if "FOLLOW" in user:
            if "read-again" not in seen:
                return call("read-again", "read", path=self.path)
            assert "subtotal=29" in seen["read-again"], seen["read-again"]
            return {"content": "preserved"}
        if "CALCULATE" in user:
            if "produce" not in seen:
                return call(
                    "produce",
                    "run_command",
                    command="echo ok > private.txt && echo subtotal=29 > subtotal.txt",
                )
            if "publish" not in seen:
                return call("publish", "present", files=[{"path": "subtotal.txt"}])
            assert "@artifacts/" in seen["publish"]
            (file,) = json.loads(seen["publish"])["files"]
            assert "deliver_result" in names
            return call("select", "deliver_result", ref=file["id"])
        if "SUMMARY" in user:
            if "collaboration" not in seen:
                return call("collaboration", "load_capability", id="collaboration")
            if "delegate" not in seen:
                return call(
                    "delegate",
                    "start_agent_task",
                    agent_id=self.agent,
                    task="CALCULATE",
                    delivery="original",
                )
            child = json.loads(seen["delegate"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[child])
            assert "succeeded" in seen["wait"]
            if "workspace" not in seen:
                assert "get_task_result" in names and "run_command" not in names
                return call("workspace", "load_capability", id="workspace")
            assert {"get_task_result", "run_command"} <= names
            if "prepare" not in seen:
                return call(
                    "prepare",
                    "run_command",
                    command=(
                        'test -z "$(ls -A /inputs)" && test ! -e private.txt && '
                        "echo header > report.txt && echo before-collection"
                    ),
                )
            assert "before-collection" in seen["prepare"]
            if "collect" not in seen:
                return call("collect", "get_task_result", task_id=child)
            page = json.loads(seen["collect"])
            (file,) = page["artifacts"]
            assert page["delivery"] == "original"
            assert page["original"]["id"] == file["id"]
            assert page["result"] == "subtotal=29\n"
            self.path = file["input_path"]
            assert self.path == f"/inputs/{file['id']}/subtotal.txt"
            if "check" not in seen:
                return call("check", "read", path=self.path)
            assert "subtotal=29" in seen["check"], seen["check"]
            if "combine" not in seen:
                command = (
                    "set -eu\n"
                    "test ! -e private.txt\n"
                    'test -z "$(find -L /inputs -name private.txt)"\n'
                    f"(echo x > {shlex.quote(self.path)}) 2>/dev/null && exit 12\n"
                    f"cat {shlex.quote(self.path)} >> report.txt\n"
                    "cat report.txt"
                )
                return call("combine", "run_command", command=command)
            assert "header" in seen["combine"] and "subtotal=29" in seen["combine"]
            if "report" not in seen:
                return call("report", "present", files=[{"path": "report.txt"}])
            return {"content": "combined"}
        raise AssertionError("Unknown scenario")


def check(app, db, model):
    draft = app(
        "agents",
        name="Accounting",
        description="Deliver subtotal",
        instructions="Calculate a subtotal.",
        tools=["execution"],
    )
    agent = draft["id"]
    model.scenario.agent = agent
    trial = app.start_trial(draft)
    app.wait(*trial)
    app.publish(agent, trial[1])
    cid, root = app.start("SUMMARY", "summary")
    result = app.wait(cid, root, seconds=120)
    assert result["result"] == "combined"
    (file,) = result["artifacts"]
    response = app.client.get("workspace/file", params={"path": file["path"]})
    assert response.content == b"header\nsubtotal=29\n"
    (child,) = [t for t in app.tasks(cid) if t["parent_id"] == root]
    assert guest(db, root)["instance_id"] != guest(db, child["id"])["instance_id"]
    print(
        "PASS one isolated guest per task, explicit read-only delivery to a live guest",
        flush=True,
    )
    fork = app(f"conversations/{cid}/fork", source_task_id=root)["id"]
    for branch in (cid, fork):
        _, tid = app.start("FOLLOW", "follow-" + branch, branch)
        assert app.wait(branch, tid)["result"] == "preserved"
        guest(db, tid)
    print("PASS only collected files follow the parent into the next task and fork")

    cid = app("conversations")["id"]

    def upload(name, value):
        return (
            app.client.post(
                f"conversations/{cid}/inputs", files={"file": (name, value)}
            )
            .raise_for_status()
            .json()["id"]
        )

    model.scenario.allowed = upload("quote.txt", b"approved-quote")
    model.scenario.private = upload("cost.txt", b"private-cost")
    tid = app(
        f"conversations/{cid}/runs",
        text="DELEGATE_FILES",
        request_id="scope",
        delegable_file_ids=[model.scenario.allowed],
    )["id"]
    assert app.wait(cid, tid, seconds=90)["result"] == "scope confirmed"
    print("PASS only the selected upload reached the child model and sandbox")


def one_slot(app, db, scenario):
    first, a = app.start("occupy", "occupy")
    assert scenario.occupied.wait(35)

    def waiting(cid):
        return (
            app.get(f"conversations/{cid}/graph")["calls"][0]["activity"]
            == "waiting_sandbox"
        )

    try:
        other, b = app.start("blocked", "blocked")
        until(lambda: waiting(other), "waiting to cancel", seconds=12)
        app(f"conversations/{other}/stop", task_id=b)
        app.wait(other, b, "cancelled", seconds=10)
        assert not db.execute(
            "SELECT 1 FROM sandbox_binding WHERE task_id=%s", (b,)
        ).fetchone()
        last, c = app.start("next-slot", "occupy-next")
        until(lambda: waiting(last), "next waiting guest", seconds=12)
        assert app.wait(*app.start("chat", "chat"))["result"] == "independent"
        active = db.execute(
            "SELECT task_id FROM sandbox_binding WHERE released_at IS NULL"
        ).fetchall()
        assert active == [{"task_id": a}], active
    finally:
        scenario.release.set()
    assert app.wait(first, a)["result"] == app.wait(last, c)["result"] == "executed"
    assert guest(db, a)["instance_id"] != guest(db, c)["instance_id"]
    print(
        "PASS one guest slot, cancelled waiter, independent chat, released slot reused"
    )
    _, follow = app.start("previous slot output", "old-command", first)
    assert app.wait(first, follow)["result"] == "recalled"
    assert not db.execute(
        "SELECT 1 FROM sandbox_binding WHERE task_id=%s", (follow,)
    ).fetchone()
    print("PASS recalled the earlier command after shutdown without a new guest")


def revoke_live_skill(app, db):
    cid, initial = app.start("SAVE_BASE", "before-emergency")
    assert app.wait(cid, initial)["result"] == "saved"
    baseline = guest(db, initial)["checkpoint_ref"]
    assert baseline
    skill = (
        app.client.post(
            "skills/upload",
            files={
                "file": (
                    "SKILL.md",
                    b"---\nname: revocation-check\ndescription: Isolation check\n"
                    b"---\nREVOKE_ME",
                )
            },
        )
        .raise_for_status()
        .json()
    )
    app.client.put(f"skill-installations/{skill['id']}").raise_for_status()
    _, running = app.start("/revocation-check INTERRUPT", "emergency", cid)
    until(
        lambda: db.execute(
            "SELECT 1 FROM task_operation WHERE task_id=%s AND tool='run_command' "
            "AND receipt IS NULL AND EXISTS (SELECT 1 FROM task_operation "
            "WHERE task_id=%s AND tool='run_command' AND receipt IS NOT NULL)",
            (running, running),
        ).fetchone(),
        "second command in flight",
        seconds=40,
    )

    def revoke():
        return app.client.put(
            f"skills/{skill['id']}/state?emergency=true",
            json={"enabled": False, "revision": skill["revision"]},
        )

    # A concurrent holder is allowed to recheck the Skill under the root
    # lock. Revocation must not deadlock or report partial success.
    with db.transaction():
        db.execute("SELECT id FROM task WHERE id=%s FOR UPDATE", (running,))
        assert revoke().status_code == 409
        assert db.execute(
            "SELECT enabled FROM skill WHERE id=%s", (skill["id"],)
        ).fetchone()["enabled"]
    assert revoke().raise_for_status().json()["stopping"] == 1
    app.wait(cid, running, "cancelled", seconds=25)
    assert guest(db, running)["checkpoint_ref"] == baseline
    _, resumed = app.start("CHECK_BASE", "after-emergency", cid)
    assert app.wait(cid, resumed)["result"] == "restored"
    assert guest(db, resumed)["instance_id"] != guest(db, running)["instance_id"]
    print("PASS Skill revocation interrupts sandbox, retains only prior workspace")


if __name__ == "__main__":
    image = image_path(Settings())
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(Delivery()) as model,
    ):
        dsn, db = connect(*pg)
        env = {
            "ORCHMESH_SANDBOX_IMAGE_DIR": str(image),
            "ORCHMESH_MAX_ACTIVE_SANDBOXES": "1",
            "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
        }
        with (
            db,
            api(
                Path(folder), model, secrets.token_urlsafe(20), dsn, overrides=env
            ) as app,
        ):
            check(app, db, model)
            one_slot(app, db, model.scenario)
            revoke_live_skill(app, db)
