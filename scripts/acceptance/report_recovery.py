"""Two reports, three worker crashes and isolated gVisor workspaces.

The scripted model uses synthetic notes. No web lookups or provider requests.
The live report check separately exercises model choices and reviewed sources.
"""

import asyncio
import json
import secrets
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from agent_publication import reader, register
from harness import api, call, model_server
from live_report import NAMES, check_sources, verify_report
from postgres import connect, database, docker, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path


class Report:
    def __init__(self, topic, *, interrupt_command=False):
        self.topic = topic
        self.interrupt_command = interrupt_command
        self.preference = "preference-" + secrets.token_hex(6)
        self.marker = "source-" + secrets.token_hex(6)
        self.sources = {
            "checked_at": "2026-12-23",
            "sources": [
                {"title": title, "url": url, "notes": f"{title} fixture {self.marker}"}
                for title, url in (
                    ("A2A", "https://a2a-protocol.org/latest/specification/"),
                    ("MCP", "https://modelcontextprotocol.io/specification/latest"),
                    ("A2A SDK", "https://github.com/a2aproject/a2a-python"),
                    ("MCP SDK", "https://github.com/modelcontextprotocol/python-sdk"),
                )
            ],
        }
        check_sources(self.sources)

    def prepare(self, app):
        app("context/memory", content=self.preference)
        self.cid = app("conversations")["id"]
        upload = app.client.post(
            f"conversations/{self.cid}/inputs",
            files={"file": ("notes.json", json.dumps(self.sources).encode())},
        )
        self.file = upload.raise_for_status().json()["id"]

    def start(self, app):
        self.root = app(
            f"conversations/{self.cid}/runs",
            text=f"REPORT {self.topic}",
            request_id="report",
            delegable_file_ids=[self.file],
        )["id"]

    def check_progress(self, app, version, stage):
        root, child = app.tasks(self.cid)
        assert root["id"] == child["parent_id"] == self.root
        assert version and child["version_id"] == version
        if stage == "research":
            self.child = child["id"]
            assert child["status"] == "running"
            assert root["waiting_for"] == [self.child]
        else:
            assert child["id"] == self.child and child["status"] == "succeeded"
            assert json.loads(child["result"]) == self.sources
        if stage:
            assert not root["artifacts"]

    def rendering(self, admin, db):
        # The API exposes a pending operation before Docker starts the command.
        # Resolve the disposable guest ID only to time this particular SIGKILL.
        if admin.diagnostic(self.root)["operation"] != "pending":
            return False
        box = db.execute(
            "SELECT instance_id FROM sandbox_binding "
            "WHERE task_id=%s AND released_at IS NULL",
            (self.root,),
        ).fetchone()
        return json.loads(
            docker("inspect", "--format", "{{json .ExecIDs}}", box["instance_id"])
        )

    def review(self, app, admin):
        pending = app.wait(self.cid, self.root, "waiting")
        assert pending["reasons"] == ["review"] and not pending["artifacts"]
        assert admin.diagnostic(self.root)["operation"] == "unknown"
        (q,) = pending["actions"]
        body = {
            "pause_id": q["pause_id"],
            "call_id": q["call_id"],
            "answer": {"kind": "review", "acknowledge": True},
        }
        path = f"tasks/{self.root}/answers"
        assert admin.client.post(path, json=body).status_code == 404
        app(path, **body)

    def verify(self, app, other, peer, db):
        result = app.wait(self.cid, self.root)
        assert result["result"] == "delivered " + self.marker
        last = guest(db, self.root, count=2 if self.interrupt_command else 1)
        assert last["instance_id"] != guest(db, self.child)["instance_id"]
        assert other.client.get(f"conversations/{self.cid}/tasks").status_code == 404
        assert other.client.get(f"conversations/{self.cid}").status_code == 404
        assert len(result["artifacts"]) == len(NAMES), result["result"]
        files = {}
        for artifact in result["artifacts"]:
            params = {"path": artifact["path"]}
            response = app.client.get("workspace/file", params=params)
            data = response.raise_for_status().content
            assert len(data) == artifact["size"]
            assert self.marker.encode() in data and peer.marker.encode() not in data
            assert (
                self.preference.encode() not in data
                and peer.preference.encode() not in data
            )
            files[artifact["name"]] = data
            assert other.client.get("workspace/file", params=params).status_code == 404
        verify_report(files, self.sources)


class Scenario:
    def __init__(self, reports):
        self.reports = reports
        self.agent = None

    @contextmanager
    def interrupt(self, stage):
        self.stage = stage
        self.ready = {r: threading.Event() for r in self.reports}
        self.release = threading.Event()
        try:
            yield
        finally:
            # The inner api() context has killed this worker. No late response
            # can complete the model step on behalf of the replacement.
            self.release.set()

    def pause(self, report, stage):
        if stage != self.stage:
            return False
        release = self.release
        self.ready[report].set()
        assert release.wait(90)
        return True

    def __call__(self, user, seen, body):
        if "TRIAL" in user:
            return {"content": "READY"}
        (report,) = [r for r in self.reports if r.topic in user]
        (other,) = [r for r in self.reports if r is not report]
        assert all(
            item not in str(body)
            for item in (other.topic, other.preference, other.file, other.marker)
        )
        assert report.file in user
        if "RESEARCH" in user:
            assert report.preference not in str(body)
            if "tools" not in seen:
                return call("tools", "load_capability", id="workspace")
            if "scan" not in seen:
                return call(
                    "scan",
                    "run_command",
                    command=(
                        "set -eu\n"
                        "uname -r | grep -q gvisor\n"
                        f'test "$(ls -A /inputs)" = "{report.file}"\n'
                        f"cat /inputs/{report.file}/notes.json"
                    ),
                )
            notes = json.loads(seen["scan"])["stdout"]
            assert json.loads(notes) == report.sources
            if self.pause(report, "research"):
                return {"content": "discarded"}
            return {"content": notes}

        assert report.preference in str(body)
        if "team" not in seen:
            return call("team", "load_capability", id="collaboration")
        if "delegate" not in seen:
            return call(
                "delegate",
                "start_agent_task",
                agent_id=self.agent,
                task="RESEARCH " + report.topic,
                input_ids=[report.file],
                delivery="report",
            )
        child = json.loads(seen["delegate"])["task_id"]
        if "wait" not in seen:
            return call("wait", "wait_for_tasks", task_ids=[child])
        assert "succeeded" in seen["wait"] and report.marker not in seen["wait"]
        if "collect" not in seen:
            assert report.marker not in str(body)
            if self.pause(report, "before-collection"):
                return {"content": "discarded"}
            return call("collect", "get_task_result", task_id=child)
        sources = json.loads(json.loads(seen["collect"])["result"])
        assert sources == report.sources
        if "workspace" not in seen:
            return call("workspace", "load_capability", id="workspace")
        if report.interrupt_command:
            if "partial" not in seen:
                self.ready[report].set()
                return call(
                    "partial",
                    "run_command",
                    command="echo '# A2A and MCP' > partial.md && sleep 90",
                    timeout=120,
                )
            assert "unknown" in seen["partial"]
        if "draft" not in seen:
            return call(
                "draft",
                "run_command",
                command=f"""python3 - <<'PY'
import platform
from pathlib import Path
assert platform.release().endswith("gvisor")
assert not Path("partial.md").exists()
notes = {sources!r}
with open("report.md", "x") as f:
    print("# 内部智能体平台中 A2A 与 MCP 的职责分工", file=f)
    print("事实：A2A 涉及智能体间任务，MCP 提供工具接口。", file=f)
    print("推断：可调用工具。不确定项：授权。", notes["sources"][0]["notes"], file=f)
    for row in notes["sources"]:
        print("[{{title}}]({{url}})".format(**row), file=f)
print("draft-ready")
PY""",
            )
        assert "draft-ready" in seen["draft"], seen["draft"]
        if "finish" not in seen:
            if self.pause(report, "rendering"):
                return {"content": "discarded"}
            return call(
                "finish",
                "run_command",
                command=f"""python3 - <<'PY'
import json
notes = {sources!r}
head, *body = open("report.md").read().splitlines()
with open("report.html", "x") as out:
    print("<html><body><h1>" + head[2:] + "</h1>", *body[:2], file=out)
    for row in notes["sources"]:
        print('<a href="{{url}}">{{title}}</a>'.format(**row), file=out)
    print("</body></html>", file=out)
with open("sources.json", "x") as f:
    json.dump(notes, f)
print("reports-ready")
PY""",
            )
        assert "reports-ready" in seen["finish"], seen["finish"]
        if "deliver" not in seen:
            return call(
                "deliver", "present", files=[{"path": n} for n in sorted(NAMES)]
            )
        return {"content": "delivered " + report.marker}


def run(data, pg):
    dsn, db = connect(*pg)
    admin, password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    a, b = Report("CASE_INDIGO"), Report("CASE_JADE", interrupt_command=True)
    env = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(image_path(Settings(_env_file=None))),
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }
    scenario = Scenario([a, b])
    with db, model_server(scenario) as model:
        version = None
        for stage in ("research", "before-collection", "rendering", None):
            with (
                scenario.interrupt(stage),
                api(data, model, admin, dsn, overrides=env) as app,
            ):
                if stage == "research":
                    draft = app(
                        "agents",
                        name="Source researcher",
                        instructions="Check supplied public notes.",
                        tools=["execution"],
                    )
                    trial = app.start_trial(draft)
                    app.wait(*trial)
                    scenario.agent = draft["id"]
                    version = app.publish(draft["id"], trial[1])["published_version"]
                    asyncio.run(register(dsn, password))
                with reader(app, password) as user:
                    if stage == "research":
                        a.prepare(app)
                        b.prepare(user)
                        a.start(app)
                        b.start(user)
                        app.wait(a.cid, a.root, "waiting")
                        user.wait(b.cid, b.root, "waiting")
                    if stage:
                        for ready in scenario.ready.values():
                            assert ready.wait(45), stage
                        if stage == "rendering":
                            until(
                                lambda: b.rendering(app, db),
                                "guest rendering a partial report",
                            )
                    else:
                        b.review(user, app)
                        a.verify(app, user, b, db)
                        b.verify(user, app, a, db)
                    a.check_progress(app, version, stage)
                    b.check_progress(user, version, stage)
            if stage:
                print("PASS two reports in flight, interrupted at", stage, flush=True)
        for action in (
            "delegate",
            "scan",
            "wait",
            "collect",
            "draft",
            "finish",
            "deliver",
        ):
            assert model.actions.count(action) == 2, model.actions
        assert model.actions.count("partial") == 1
        print("PASS interrupted command reviewed once, committed work retained")
        print("PASS same researcher, private preferences, results and downloads")


if __name__ == "__main__":
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        run(Path(folder), pg)
