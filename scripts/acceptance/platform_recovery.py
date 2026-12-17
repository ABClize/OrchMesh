"""Crash only the API process and disposable PostgreSQL container created here."""

import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import psycopg
from orchmesh.config import Settings
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]


def until(check, what, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.2)
    raise TimeoutError(what)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


@contextmanager
def database():
    password = secrets.token_hex(20)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "-d",
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD",
            "-e",
            "POSTGRES_USER=orchmesh",
            "postgres:16.10",
        ],
        env={**os.environ, "POSTGRES_PASSWORD": password},
        text=True,
    ).strip()
    try:
        yield container, password
    finally:
        docker("rm", "-fv", container)


def connect(container, password):
    endpoint = docker("port", container, "5432/tcp")
    assert endpoint.startswith("127.0.0.1:")
    dsn = f"postgresql://orchmesh:{password}@{endpoint}/orchmesh"

    def ready():
        try:
            return psycopg.connect(
                dsn, autocommit=True, row_factory=dict_row, connect_timeout=2
            )
        except psycopg.OperationalError:
            return None

    return dsn, until(ready, "PostgreSQL did not recover")


class Scenario(BaseHTTPRequestHandler):
    """Only the model is scripted. The real worker calls each tool."""

    agent = None
    workspace_marker = secrets.token_hex(16)
    actions = []

    def log_message(self, *args):
        pass

    def respond(self, messages):
        user = " ".join(str(m["content"]) for m in messages if m["role"] == "user")
        observations = {
            m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"
        }

        def call(label, name, **kwargs):
            return {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": label,
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(kwargs)},
                    }
                ]
            }

        if "TRIAL_READY" in user:
            return {"content": "READY"}
        if "CHILD_VERIFY" in user:
            if "effect" not in observations:
                return call("effect", "mcp__journal__get_marker")
            if "MCP_AUTOLOAD_OK" not in observations["effect"]:
                return {"content": "EFFECT_ERROR"}
            if "CONFIRM_847" in user or "CONFIRM_847" in observations.get(
                "question", ""
            ):
                return {"content": "CHILD_RESULT_847"}
            return call(
                "question",
                "ask_user_question",
                questions=[
                    {
                        "id": "choice",
                        "question": "Approval code?",
                        "options": [{"label": "Yes"}, {"label": "No"}],
                    }
                ],
            )
        if "ROOT_VERIFY" in user:
            if "delegate" not in observations:
                return call(
                    "delegate",
                    "start_agent_task",
                    agent_id=self.agent,
                    task="CHILD_VERIFY",
                    work_key="durable-child",
                )
            child = json.loads(observations["delegate"])["task_id"]
            if "wait" not in observations:
                return call("wait", "wait_for_tasks", task_ids=[child])
            if "read" not in observations:
                return call("read", "get_task_result", task_id=child)
            if "CHILD_RESULT_847" in observations["read"]:
                if "workspace" not in observations:
                    return call(
                        "workspace", "read", file_path="/workspace/before-restart.txt"
                    )
                if self.workspace_marker in observations["workspace"]:
                    return {"content": "ROOT_RESULT_847"}
        return {"content": "UNEXPECTED"}

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        delta = self.respond(body["messages"])
        action = (
            delta["tool_calls"][0]["id"] if "tool_calls" in delta else delta["content"]
        )
        self.actions.append(action)
        print("model:", action, flush=True)
        if len(self.actions) > 16:
            delta = {"content": "LIMIT"}
        finish = "tool_calls" if "tool_calls" in delta else "stop"
        payload = (
            "".join(
                "data: "
                + json.dumps(
                    {
                        "id": "local",
                        "choices": [{"index": 0, "delta": d, "finish_reason": r}],
                    }
                )
                + "\n\n"
                for d, r in [(delta, None), ({}, finish)]
            )
            + "data: [DONE]\n\n"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload.encode())


@contextmanager
def api(checkout, data, model, password, dsn):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    cwd = checkout / "apps/server"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(data),
        "PYTHONPATH": str(cwd / "src"),
        "ORCHMESH_DATABASE_URL": dsn.replace("postgresql://", "postgresql+psycopg://"),
        "ORCHMESH_DSH_IMAGE": Settings(_env_file=None).dsh_image,
        "ORCHMESH_DATA_DIR": str(data),
        "ORCHMESH_PORT": str(port),
        "ORCHMESH_RUNTIME_DIR": str(checkout / "apps/runtime"),
        "ORCHMESH_BOOTSTRAP_ADMIN_EMAIL": "acceptance@example.com",
        "ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD": password,
        "ORCHMESH_MODELS": "[]",
        "ORCHMESH_DEFAULT_MODEL": "default",
        "ORCHMESH_MODEL_ID": "local-model",
        "ORCHMESH_MODEL_API_KEY": "local-only",
        "ORCHMESH_MODEL_API": "openai-completions",
        "ORCHMESH_MODEL_REASONING_EFFORTS": "{}",
        "ORCHMESH_MODEL_BASE_URL": f"http://127.0.0.1:{model.server_port}/v1",
        "ORCHMESH_HTTP_PROXY": "",
        "ORCHMESH_SEARCH_API_KEY": "",
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=cwd,
        env=env,
        check=True,
        timeout=45,
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "orchmesh.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=cwd,
        env=env,
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api/", trust_env=False, timeout=10
        ) as client:

            def login():
                if proc.poll() is not None:
                    raise RuntimeError("API exited")
                try:
                    r = client.post(
                        "login/access-token",
                        data={
                            "username": "acceptance@example.com",
                            "password": password,
                        },
                    )
                    r.raise_for_status()
                    return r.json()["access_token"]
                except httpx.ConnectError:
                    return None

            client.headers["Authorization"] = "Bearer " + until(login, "API startup")

            def post(path, **body):
                r = client.post(path, json=body)
                if not r.is_success:
                    raise RuntimeError((path, r.status_code))
                return r.json()

            yield post
            assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=8)


def tasks(db, root):
    rows = db.execute(
        """select t.id,t.parent_id,t.session_id,t.session_start_seq,t.session_end_seq,
         t.a2a_id,t.status,t.questions,t.messages,w.status as workflow,
         w.recovery_attempts as attempts,w.started_at_epoch_ms as started
         from task t join dbos.workflow_status w on w.workflow_uuid=t.id
         where t.root_id=%s order by t.parent_id nulls first""",
        (root,),
    ).fetchall()
    for row in rows:
        if row["status"] in ("failed", "stopped") or row["workflow"] == "ERROR":
            raise RuntimeError((row["status"], row["workflow"], Scenario.actions))
    return rows


def identity(rows):
    return [
        (r["id"], r["session_id"], r["session_start_seq"], r["a2a_id"]) for r in rows
    ]


def checkpoints(db, child):
    return db.execute(
        """select function_id,function_name,output,completed_at_epoch_ms
           from dbos.operation_outputs where workflow_uuid=%s order by function_id""",
        (child,),
    ).fetchall()


def verify_replay(db, child, saved):
    # The receive step fills a lower sequence number after its timer is saved.
    replayed = checkpoints(db, child)
    assert all(c in replayed for c in saved), "A durable checkpoint changed"


def scenario(old, data, model, mcp, journal, container, secret):
    admin = secrets.token_urlsafe(20)
    dsn, db = connect(container, secret)
    with db, api(old, data, model, admin, dsn) as post:
        connection = post("mcp", name="journal", url=mcp)
        agent = post(
            "agents",
            name="Recovery",
            description="Acceptance only",
            instructions="Check a receipt.",
            tools=[],
            knowledge_ids=[],
            mcps=[{"id": connection["id"]}],
        )["id"]
        Scenario.agent = agent
        trial = post("conversations", agent_id="draft:" + agent)["id"]
        test = post(
            f"conversations/{trial}/runs", text="TRIAL_READY", request_id="trial"
        )["id"]
        until(lambda: tasks(db, test)[0]["workflow"] == "SUCCESS", "trial")
        post(f"agents/{agent}/publish", confirm=True)
        cid = post("conversations")["id"]
        path = f"conversations/{cid}/runs"
        request = {"text": "ROOT_VERIFY", "request_id": "recovery-root"}
        root = post(path, **request)["id"]

        def blocked():
            rows = tasks(db, root)
            if (
                len(rows) == 2
                and rows[1]["questions"]
                and db.execute(
                    "select 1 from task_wait where waiter_id=%s and dependency_id=%s",
                    (root, rows[1]["id"]),
                ).fetchone()
            ):
                return rows

        before = until(blocked, "question and wait edge")
        child = before[1]["id"]
        assert before[1]["a2a_id"] and all(r["workflow"] == "PENDING" for r in before)
        assert all(
            r["session_id"] and r["session_start_seq"] is not None for r in before
        )
        assert before[1]["session_id"] != before[0]["session_id"]
        assert journal.read_text() == "effect\n"
        assert not checkpoints(db, child)
        assert before[1]["questions"][0]["callId"] == "question"
        docker(
            "exec",
            "--user",
            "node",
            "orchmesh-task-" + root,
            "/usr/local/bin/node",
            "-e",
            "require('fs').writeFileSync('/workspace/before-restart.txt',"
            "process.argv[1],{flag:'wx'})",
            Scenario.workspace_marker,
        )
        print("Old API interrupted with parent waiting and child asking", flush=True)
    for stage in (1, 2):
        docker("kill", container)
        docker("start", container)
        dsn, db = connect(container, secret)
        with db, api(ROOT, data, model, admin, dsn) as post:

            def reclaimed():
                rows = tasks(db, root)
                if len(rows) == 2 and all(
                    r["started"]
                    and r["started"] > oldrow["started"]
                    and r["workflow"] == "PENDING"
                    for r, oldrow in zip(rows, before)
                ):
                    return rows

            after = until(reclaimed, "workflow reclaim")
            assert identity(after) == identity(before)
            assert all(r["attempts"] == stage + 1 for r in after)
            assert post(path, **request)["id"] == root
            if stage == 1:

                def waiting():
                    saved = checkpoints(db, child)
                    if [c["function_name"] for c in saved] == [
                        "run_session",
                        "publish",
                        "DBOS.sleep",
                    ]:
                        assert all(c["output"] for c in saved)
                        return saved

                saved = until(waiting, "child run and publish checkpoints")
                assert tasks(db, root)[1]["questions"][0]["callId"] == "question"
                print(
                    "New API interrupted after run_session and publish checkpoints",
                    flush=True,
                )
                before = after
                continue
            verify_replay(db, child, saved)
            assert db.execute(
                "select 1 from task_wait where waiter_id=%s and dependency_id=%s",
                (root, child),
            ).fetchone()
            answer = {
                "call_id": "question",
                "answer": {"answers": [{"id": "choice", "custom": "CONFIRM_847"}]},
            }
            for _ in range(2):
                post(f"tasks/{child}/answers", **answer)

            def completed():
                rows = tasks(db, root)
                if len(rows) == 2 and all(
                    r["workflow"] == "SUCCESS" and r["status"] == "completed"
                    for r in rows
                ):
                    return rows

            final = until(completed, "completion")
            assert identity(final) == identity(before)
            for row, marker in zip(final, ("ROOT_RESULT_847", "CHILD_RESULT_847")):
                reply = row["messages"][-1]
                assert reply["role"] == "assistant"
                assert [
                    p.get("text") for p in reply["content"] if p.get("type") == "text"
                ] == [marker]
            assert all(r["session_end_seq"] > r["session_start_seq"] for r in final)
            assert not db.execute("select 1 from task_wait").fetchall()
            assert (
                len(
                    db.execute(
                        "select 1 from task_answer where task_id=%s", (child,)
                    ).fetchall()
                )
                == 1
            )
            assert (
                len(
                    db.execute(
                        "select 1 from task where root_id=%s", (root,)
                    ).fetchall()
                )
                == 2
            )
            assert journal.read_text() == "effect\n"
            verify_replay(db, child, saved)
            assert all(r["attempts"] == 3 for r in final)
            assert Scenario.actions == [
                "READY",
                "delegate",
                "wait",
                "effect",
                "question",
                "CHILD_RESULT_847",
                "read",
                "workspace",
                "ROOT_RESULT_847",
            ]
            assert not docker(
                "ps",
                "-a",
                "--filter",
                f"name=^orchmesh-task-{root}$",
                "--format",
                "{{.ID}}",
            )
            print(
                "Recovery passed",
                [(r["workflow"], r["attempts"]) for r in final],
                flush=True,
            )


def main():
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    old = Path(sys.argv[1]).resolve()
    docker(
        "image", "inspect", Settings(_env_file=None).dsh_image, "--format", "{{.Id}}"
    )
    with (
        tempfile.TemporaryDirectory() as temp,
        ThreadingHTTPServer(("127.0.0.1", 0), Scenario) as model,
    ):
        threading.Thread(target=model.serve_forever, daemon=True).start()
        data = Path(temp)
        journal = data / "journal"
        service = subprocess.Popen(
            [
                "node",
                str(ROOT / "apps/server/tests/fixtures/mcp_server.mjs"),
                str(ROOT / "apps/runtime"),
                "0",
                str(journal),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            mcp = json.loads(service.stdout.readline())["url"]
            with database() as (container, secret):
                scenario(old, data, model, mcp, journal, container, secret)
        finally:
            service.kill()
            service.wait()
            model.shutdown()
            # A failing run may have been stopped before terminal cleanup.
            for work in data.glob("workspaces/*/*/work"):
                workspace_id = hashlib.sha256(str(work.resolve()).encode()).hexdigest()
                for cid in docker(
                    "ps",
                    "-qa",
                    "--filter",
                    "label=orchmesh.task=true",
                    "--filter",
                    f"label=orchmesh.workspace={workspace_id}",
                ).splitlines():
                    docker("rm", "-f", cid)


if __name__ == "__main__":
    main()
