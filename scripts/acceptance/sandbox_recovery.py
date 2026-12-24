"""Exercise the actual Docker/gVisor boundary through HTTP with a scripted model."""

import hashlib
import json
import secrets
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, until

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path

SOURCE = b"input=42\n"
VALUE = b"answer=42\n"
BINARY = bytes(range(256)) * 4000


class Scenario:
    source = ""

    def __init__(self):
        self.committed = threading.Event()
        self.release = threading.Event()

    def __call__(self, user, seen, body):
        names = {d["function"]["name"] for d in body["tools"]}
        assert not names.intersection({"bash", "request_execution"})
        assert "read" in names
        if "just-skill" in user:
            assert "run_command" not in names and "save_skill_draft" not in names
            if "skill" not in seen:
                return call("skill", "read", path="/skills/skill-creator/SKILL.md")
            assert "skill-creator" in seen["skill"], seen["skill"][:150]
            return {"content": "no guest"}
        if (
            "run_command" not in names
            and "branch" not in user
            and "read-back" not in user
        ):
            label = "workspace-next" if "follow" in user else "workspace"
            assert label not in seen and "load_capability" in names
            return call(label, "load_capability", id="workspace")
        if "run_command" in names:
            assert {"write", "edit", "grep", "glob", "present"} <= names
        if "broken-image" in user:
            if "missing-image" not in seen:
                return call("missing-image", "run_command", command="echo NOT_EXECUTED")
            result = seen["missing-image"]
            assert "SANDBOX_STORAGE" in result and "NOT_EXECUTED" not in result, result
            return {"content": "image unavailable"}
        if "skill-save" in user:
            if "missing" not in seen:
                return call("missing", "write", path="demo/SKILL.md", content="invalid")
            assert "Wrote" in seen["missing"], seen
            if "skill-author" not in seen:
                assert "save_skill_draft" not in names
                return call("skill-author", "load_capability", id="skill_authoring")
            assert "save_skill_draft" in names
            if "invalid" not in seen:
                return call("invalid", "save_skill_draft", path="/workspace/demo")
            assert "SKILL_FRONTMATTER_REQUIRED" in seen["invalid"], seen
            if "fix" not in seen:
                return call(
                    "fix",
                    "write",
                    path="demo/SKILL.md",
                    content=(
                        "---\nname: demo\ndescription: Demo Skill\n---\nUse this demo."
                    ),
                )
            assert "Wrote" in seen["fix"], seen
            if "script" not in seen:
                return call(
                    "script",
                    "run_command",
                    command=(
                        "python3 /skills/skill-creator/scripts/quick_validate.py "
                        "/workspace/demo && echo CHECKED"
                    ),
                )
            assert "CHECKED" in seen["script"], seen
            if "saved" not in seen:
                return call("saved", "save_skill_draft", path="/workspace/demo")
            assert "orchmesh.skill-draft" in seen["saved"], seen
            return {"content": "draft saved"}
        if "recover-disk" in user:
            if "commit" not in seen:
                return call("commit", "run_command", command="echo once >> count")
            if "verify" not in seen:
                self.committed.set()
                self.release.wait(20)
                return call("verify", "run_command", command="wc -l count && cat count")
            if "1 count" not in seen["verify"]:
                print("FAIL recover", seen, flush=True)
                return {"content": "lost"}
            return {"content": "reattached"}
        if "command-timeout" in user:
            command = "echo partial > incomplete; sleep 5; echo done >> incomplete"
            if "slow" not in seen:
                return call("slow", "run_command", command=command, timeout=1)
            assert "unknown" in seen["slow"], seen
            if "longer" not in seen:
                return call("longer", "run_command", command=command, timeout=8)
            assert "UNCONFIRMED_OPERATION" in seen["longer"], seen
            return {"content": "not repeated"}
        if "uncertain" in user or "cancel-vm" in user:
            if "long" in seen:
                assert "unknown" in seen["long"], seen
                if "retry" not in seen:
                    return call(
                        "retry",
                        "run_command",
                        command="echo unsafe > partial ; sleep 90",
                        timeout=130,
                    )
                assert "UNCONFIRMED_OPERATION" in seen["retry"]
                return {"content": "unverified"}
            return call(
                "long",
                "run_command",
                command="echo unsafe > partial ; sleep 90",
                timeout=130,
            )
        if "follow" in user:
            if "next" not in seen:
                return call(
                    "next",
                    "run_command",
                    command=(
                        "cat result.txt; sha256sum test.bin; echo updated > result.txt"
                    ),
                )
            assert (
                "answer=42" in seen["next"]
                and hashlib.sha256(BINARY).hexdigest() in seen["next"]
            ), seen["next"]
            return {"content": "restored"}
        if "branch" in user:
            if "past" not in seen:
                return call("past", "read", path="result.txt")
            assert "answer=42" in seen["past"] and "updated" not in seen["past"], seen[
                "past"
            ]
            return {"content": "isolated"}
        if "answer" in user:
            if "save" not in seen:
                return call("save", "write", path="paused", content="remember")
            if "ask" not in seen:
                return call(
                    "ask",
                    "ask_user_question",
                    questions=[
                        {
                            "header": "choose",
                            "question": "Continue?",
                            "options": [{"label": "A"}, {"label": "B"}],
                        }
                    ],
                )
            if "text-only" in user and "read-back" not in user:
                return {"content": "answered"}
            if "after" not in seen:
                return call("after", "read", path="paused")
            assert "remember" in seen["after"], seen["after"]
            return {"content": "resumed"}
        command = (
            "set -eu\n"
            'test "$(id -u)" != 0\n'
            "test ! -e /var/run/docker.sock\n"
            "test -e /skills/skill-creator/SKILL.md\n"
            f"(echo altered > {self.source}) 2>/dev/null && exit 10\n"
            "(echo altered > /skills/skill-creator/SKILL.md) 2>/dev/null && exit 11\n"
            f"grep -q input=42 {self.source}\n"
            "node -e \"console.log('node-ok')\"\n"
            "python3 -c 'import os,socket;s=socket.socket();s.settimeout(2);"
            'v=os.statvfs("/workspace");assert 0<v.f_blocks*v.f_frsize<=4*1024**3;'
            'assert os.uname().release.endswith("gvisor");'
            'assert s.connect_ex(("1.1.1.1",443))!=0;'
            'open("test.bin","wb").write(bytes(range(256))*4000);'
            'print("offline-ok")\'\n'
            "python3 main.py > result.txt && cat result.txt"
        )
        chain = [
            ("input", "read", {"path": self.source}, "input=42"),
            (
                "input-glob",
                "glob",
                {"path": "/inputs", "pattern": "*.txt"},
                self.source,
            ),
            (
                "input-grep",
                "grep",
                {"path": "/inputs", "pattern": "input=42"},
                self.source,
            ),
            (
                "create",
                "write",
                {"path": "main.py", "content": "print('answer=0')\n"},
                "Wrote",
            ),
            (
                "stale",
                "write",
                {"path": "main.py", "expected_hash": "stale", "content": "lost"},
                "INVALID_EDIT",
            ),
            (
                "edit",
                "edit",
                {
                    "path": "/workspace/main.py",
                    "old_text": "answer=0",
                    "new_text": "answer=42",
                },
                "Edited",
            ),
            ("find", "glob", {"pattern": "*.py"}, "main.py"),
            ("grep", "grep", {"pattern": "answer"}, "answer=42"),
            (
                "failure",
                "run_command",
                {"command": "echo changed >> failed.txt; exit 7"},
                "7",
            ),
            ("inspect-failure", "read", {"path": "failed.txt"}, "changed"),
            ("run", "run_command", {"command": command}, "answer=42"),
            (
                "deliver",
                "present",
                {"files": [{"path": "result.txt"}, {"path": "test.bin"}]},
                "@artifacts/",
            ),
        ]
        for label, tool, args, match in chain:
            if label not in seen:
                return call(label, tool, **args)
            if match not in seen[label]:
                print("FAIL", label, seen[label][:300], flush=True)
                return {"content": "bad " + label}
        assert "offline-ok" in seen["run"] and "node-ok" in seen["run"]
        assert seen["inspect-failure"].count("changed") == 1
        return {"content": "delivered"}


def assert_removed(process):
    assert (
        subprocess.check_output(
            ["docker", "info", "--format", "{{.ID}}"], text=True
        ).strip()
        == process["engine"]
    )
    result = subprocess.run(
        ["docker", "container", "inspect", process["id"]],
        capture_output=True,
        text=True,
    )
    assert result.returncode and "No such container: " + process["id"] in result.stderr


def guest(db, tid, *, count=1):
    rows = db.execute(
        "SELECT * FROM sandbox_binding WHERE task_id=%s ORDER BY generation", (tid,)
    ).fetchall()
    assert len(rows) == count
    for row in rows:
        proof = row["evidence"]["stop"]
        assert row["released_at"] and proof["removed"] and proof["exited"]
        assert row["instance_id"] == proof["instance_id"]
        assert_removed(proof["process"])
    return rows[-1]


def main(data, pg, image):
    dsn, db = connect(*pg)
    scenario = Scenario()
    admin = secrets.token_urlsafe(20)
    # Simulate a missing local image. Restore the good image only once
    # the failed reservation has been retired, without restarting the service.
    incomplete = data / "incomplete"
    incomplete.mkdir()
    manifest = json.loads((image / "runtime.json").read_text())
    manifest["image"] = "sha256:" + "0" * 64
    (incomplete / "runtime.json").write_text(json.dumps(manifest))
    current = data / "current"
    current.symlink_to(incomplete, target_is_directory=True)
    env = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(current),
        "ORCHMESH_MAX_ACTIVE_SANDBOXES": "1",
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }
    with db, model_server(scenario) as model:
        with api(data, model, admin, dsn, overrides=env) as app:
            tid = app.start("just-skill", "lookup")
            assert app.wait(*tid)["result"] == "no guest"
            assert not db.execute("SELECT * FROM sandbox_binding").fetchall()
            assert not (data / "grants").exists()
            print("PASS bound Skill read without sandbox", flush=True)
            cid, tid = app.start("broken-image", "bad-storage")
            assert app.wait(cid, tid, seconds=30)["result"] == "image unavailable"
            binding = db.execute(
                "SELECT * FROM sandbox_binding WHERE task_id=%s", (tid,)
            ).fetchone()
            assert binding is not None
            assert binding["released_at"] and binding["evidence"]["stop"]["removed"]
            assert not db.execute(
                "SELECT 1 FROM task_operation WHERE task_id=%s", (tid,)
            ).fetchone()
            current.unlink()
            current.symlink_to(image, target_is_directory=True)
            print("PASS incomplete image retired, no command sent", flush=True)
            cid = app("conversations")["id"]
            upload = app.client.post(
                f"conversations/{cid}/inputs", files={"file": ("input.txt", SOURCE)}
            ).json()
            scenario.source = "/inputs/" + upload["id"] + "/input.txt"
            _, one = app.start("start", "one", cid)
            delivered = app.wait(cid, one, seconds=90)
            assert delivered["result"] == "delivered", delivered["result"]
            assert len(delivered["artifacts"]) == 2
            for item in delivered["artifacts"]:
                res = app.client.get("workspace/file", params={"path": item["path"]})
                assert res.status_code == 200
                assert (
                    res.content
                    == {"result.txt": VALUE, "test.bin": BINARY}[item["name"]]
                )
            original = guest(db, one)
            assert original["checkpoint_ref"]
            (failure,) = db.execute(
                """SELECT receipt FROM task_operation WHERE task_id=%s
                AND tool='run_command' AND receipt->'result'->>'exit_code'='7'""",
                (one,),
            ).fetchall()
            assert "不要自动重跑" in failure["receipt"]["result"]["message"]
            print("PASS stale file guard and one observed change despite exit code 7")
            print(
                "PASS six tools in one sandbox, read-only grants, offline, downloads",
                flush=True,
            )
            _, second = app.start("follow", "two", cid)
            assert app.wait(cid, second)["result"] == "restored"
            new = guest(db, second)
            assert (
                new["instance_id"] != original["instance_id"]
                and new["checkpoint_ref"] != original["checkpoint_ref"]
            )
            fork = app(f"conversations/{cid}/fork", source_task_id=one)["id"]
            _, branch = app.start("branch", "three", fork)
            assert app.wait(fork, branch)["result"] == "isolated"
            guest(db, branch)
            print(
                "PASS text and binary hash restored, isolated historical fork",
                flush=True,
            )
            cid, tid = app.start("answer", "pause")
            question = app.wait(cid, tid, "waiting")["actions"][0]
            guest(db, tid)
            app(
                f"tasks/{tid}/answers",
                pause_id=question["pause_id"],
                call_id="ask",
                answer={
                    "kind": "question",
                    "answers": [{"id": "choose", "selected": ["A"]}],
                },
            )
            assert app.wait(cid, tid)["result"] == "resumed"
            guest(db, tid, count=2)
            print(
                "PASS no sandbox held during question, workspace resumes after answer",
                flush=True,
            )
            cid, tid = app.start("skill-save", "new-skill")
            assert app.wait(cid, tid)["result"] == "draft saved"
            drafts = app.get("skill-authoring/drafts")
            assert len(drafts) == 1 and drafts[0]["name"] == "demo"
            assert app.get("skill-authoring/drafts/" + drafts[0]["id"])["files"]
            guest(db, tid)
            print("PASS Skill script validation, error repair and private draft")
            cid, tid = app.start("command-timeout", "timeout")
            pending = app.wait(cid, tid, "waiting", seconds=35)
            assert pending["reasons"] == ["review"]
            assert not guest(db, tid)["checkpoint_ref"]
            review = app.diagnostic(tid)
            assert review["operation"] == "unknown" and review["pending"] == {
                "review": 1
            }
            assert review["sandbox"] == "none"
            q = pending["actions"][0]
            app(
                f"tasks/{tid}/answers",
                pause_id=q["pause_id"],
                call_id=q["call_id"],
                answer={"kind": "review", "acknowledge": True},
            )
            assert app.wait(cid, tid)["result"] == "not repeated"
            assert model.actions.count("longer") == 1
            guest(db, tid, count=1)
            (operation,) = db.execute(
                "SELECT receipt, acknowledged_at FROM task_operation WHERE task_id=%s",
                (tid,),
            ).fetchall()
            assert operation["receipt"] is None and operation["acknowledged_at"]
            assert app.diagnostic(tid)["operation"] == "acknowledged"
            print("PASS command timeout, sandbox removed, longer timeout cannot retry")
            # Keep this task paused across takeover. Its next turn uses no sandbox.
            chat, paused = app.start("answer text-only", "text-only")
            (question,) = app.wait(chat, paused, "waiting")["actions"]
            saved = guest(db, paused)
            assert saved["checkpoint_ref"]
            cid, tid = app.start("recover-disk", "worker")
            assert scenario.committed.wait(30)
            prev = db.execute(
                "SELECT * FROM sandbox_binding WHERE task_id=%s", (tid,)
            ).fetchone()
            assert prev is not None
            assert prev["instance_id"] and prev["released_at"] is None
            (info,) = json.loads(
                subprocess.check_output(
                    ["docker", "container", "inspect", prev["instance_id"]]
                )
            )
            host = info["HostConfig"]
            assert host["NanoCpus"] == 1_000_000_000 and host["PidsLimit"] == 128
            assert host["Runtime"] == "runsc" and host["Memory"] == 1024**3
            running = app.diagnostic(tid)
            assert running["sandbox"] == "bound" and running["model_active"]
        scenario.release.set()
        # Hold the release commit after SDK removal, then kill the worker.
        # The replacement must finish from the persisted candidate alone.
        db.execute("""
            CREATE FUNCTION block_release() RETURNS trigger AS $$
            BEGIN
                PERFORM pg_advisory_xact_lock(707142);
                RAISE EXCEPTION 'Injected release rollback';
            END;
            $$ LANGUAGE plpgsql
        """)
        db.execute("""
            CREATE TRIGGER block_release BEFORE UPDATE OF released_at ON sandbox_binding
            FOR EACH ROW WHEN (NEW.released_at IS NOT NULL)
            EXECUTE FUNCTION block_release()
        """)
        db.execute("SELECT pg_advisory_lock(707142)")
        try:
            with api(data, model, admin, dsn, overrides=env):
                until(
                    lambda: db.execute("""
                        SELECT 1 FROM pg_locks WHERE locktype='advisory'
                            AND objid=707142 AND NOT granted
                    """).fetchone(),
                    "release blocked after removing the box",
                )
                (sealed,) = db.execute(
                    "SELECT * FROM sandbox_binding WHERE task_id=%s", (tid,)
                ).fetchall()
                assert sealed["released_at"] is None and sealed["evidence"]["closing"]
                assert sealed["instance_id"] == prev["instance_id"]
                assert_removed(sealed["evidence"]["process"])
                assert not (data / "grants" / sealed["creation_key"]).exists()
                digest = sealed["evidence"]["candidate"]
                with zipfile.ZipFile(data / "checkpoints" / (digest + ".zip")) as seed:
                    assert seed.read("count") == b"once\n"
        finally:
            db.execute("SELECT pg_advisory_unlock(707142)")
            db.execute("DROP TRIGGER block_release ON sandbox_binding")
            db.execute("DROP FUNCTION block_release()")
        with api(data, model, admin, dsn, overrides=env) as app:
            assert app.wait(cid, tid)["result"] == "reattached"
            recovered = guest(db, tid)
            assert recovered["instance_id"] == prev["instance_id"]
            assert recovered["checkpoint_ref"] == digest
            assert model.actions.count("commit") == 1
            print(
                "PASS same box ID, exactly one append after worker takeover", flush=True
            )
            print("PASS rollback after removal reuses the sealed checkpoint")
            scenario.committed.clear()
            scenario.release.clear()
            cid, tid = app.start("recover-disk", "lost-guest")
            assert scenario.committed.wait(30)
            original = db.execute(
                "SELECT evidence FROM sandbox_binding WHERE task_id=%s", (tid,)
            ).fetchone()["evidence"]["process"]
            # The model already saw the append receipt. Lose the tmpfs before
            # the next tool call, without stopping the shared Docker engine.
            try:
                subprocess.run(
                    ["docker", "kill", original["id"]], check=True, capture_output=True
                )
            finally:
                scenario.release.set()
            assert app.wait(cid, tid)["result"] == "reattached"
            replaced = guest(db, tid)
            assert replaced["instance_id"] != original["id"]
            assert_removed(original)
            with zipfile.ZipFile(
                data / "checkpoints" / (replaced["checkpoint_ref"] + ".zip")
            ) as seed:
                assert seed.read("count") == b"once\n"
            assert model.actions.count("commit") == 2
            print("PASS confirmed append survives loss of the guest before sealing")
            assert app.wait(chat, paused, "waiting")["actions"] == [question]
            app(
                f"tasks/{paused}/answers",
                pause_id=question["pause_id"],
                call_id=question["call_id"],
                answer={
                    "kind": "question",
                    "answers": [{"id": "choose", "selected": ["B"]}],
                },
            )
            assert app.wait(chat, paused)["result"] == "answered"
            assert guest(db, paused)["instance_id"] == saved["instance_id"]
            result = db.execute(
                "SELECT resolution FROM task WHERE id=%s", (paused,)
            ).fetchone()
            assert result is not None
            assert result["resolution"]["checkpoint"] == saved["checkpoint_ref"]
            _, readback = app.start("read-back", "read-back", chat)
            assert app.wait(chat, readback)["result"] == "resumed"
            assert guest(db, readback)["instance_id"] != saved["instance_id"]
            print(
                "PASS text-only answer keeps checkpoint for next task without a sandbox"
            )
            for text in ("cancel-vm", "uncertain"):
                cid, tid = app.start(text, text)
                until(
                    lambda: db.execute(
                        "SELECT 1 FROM task_operation "
                        "WHERE task_id=%s AND receipt IS NULL",
                        (tid,),
                    ).fetchone(),
                    "dispatch",
                    45,
                )
                time.sleep(1)
                if text == "cancel-vm":
                    app(f"conversations/{cid}/stop", task_id=tid)
                    app.wait(cid, tid, "cancelled", seconds=25)
                    guest(db, tid)
                    assert app.diagnostic(tid)["sandbox"] == "none"
                    print(
                        "PASS verified process exit before cancellation",
                        flush=True,
                    )
        with api(data, model, admin, dsn, overrides=env) as app:
            pending = app.wait(cid, tid, "waiting", seconds=35)
            assert pending["reasons"] == ["review"], pending
            q = pending["actions"][0]
            failed = guest(db, tid)
            assert not failed["checkpoint_ref"]
            app(
                f"tasks/{tid}/answers",
                pause_id=q["pause_id"],
                call_id=q["call_id"],
                answer={"kind": "review", "acknowledge": True},
            )
            assert app.wait(cid, tid)["result"] == "unverified"
            assert not list((data / "grants").iterdir())
            assert model.actions.count("long") == 2
            print("PASS worker killed in command, no retry, explicit review")


if __name__ == "__main__":
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        main(Path(folder), pg, image_path(Settings()))
