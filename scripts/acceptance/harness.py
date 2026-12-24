"""Local OpenAI-compatible test fixture and the real application on a free port."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from migration import ROOT, migrate
from postgres import until


def call(label, name, /, **kwargs):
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


def batch(*responses):
    return {
        "tool_calls": [
            {**response["tool_calls"][0], "index": i}
            for i, response in enumerate(responses)
        ]
    }


def chat_calls(messages):
    return [
        part
        for message in messages
        if message["role"] == "assistant"
        for part in message["content"]
        if part["type"] == "tool-call"
    ]


class ModelServer(ThreadingHTTPServer):
    def __init__(self, scenario: Callable[[str, dict, dict], dict]):
        super().__init__(("127.0.0.1", 0), Model)
        self.scenario = scenario
        self.actions: list[str] = []
        self.requests: list[dict] = []


class Model(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = body["messages"]
        # Pydantic AI also sends tool notices as <system> blocks on the user
        # channel. Route fixtures by the real requests, retaining the full
        # payload below for assertions about context, tools and permissions.
        user = " ".join(
            str(m["content"])
            for m in messages
            if m["role"] == "user" and not str(m["content"]).startswith("<system>")
        )
        returns = {
            m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"
        }
        owner = self.server
        assert isinstance(owner, ModelServer)
        owner.requests.append(body)
        delta: dict = (
            owner.scenario(user, returns, body)
            if len(owner.requests) <= 100
            else {"content": "LIMIT"}
        )
        owner.actions.append(
            delta["tool_calls"][0]["id"] if "tool_calls" in delta else delta["content"]
        )
        finish = "tool_calls" if "tool_calls" in delta else "stop"
        base = {"id": "test", "created": int(time.time()), "model": body["model"]}
        if body.get("stream"):
            payload = (
                "".join(
                    "data: "
                    + json.dumps(
                        {
                            **base,
                            "object": "chat.completion.chunk",
                            "choices": [{"index": 0, "delta": d, "finish_reason": r}],
                        }
                    )
                    + "\n\n"
                    for d, r in [({"role": "assistant", **delta}, None), ({}, finish)]
                )
                + "data: [DONE]\n\n"
            )
            content_type = "text/event-stream"
        else:
            payload = json.dumps(
                {
                    **base,
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", **delta},
                            "finish_reason": finish,
                        }
                    ],
                }
            )
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload.encode())))
        self.end_headers()
        try:
            self.wfile.write(payload.encode())
        except (BrokenPipeError, ConnectionResetError):
            # SIGKILL during an in-flight model request is intentional.
            return


@contextmanager
def model_server(scenario):
    with ModelServer(scenario) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield server
        finally:
            server.shutdown()


class API:
    def __init__(self, client, proc):
        self.client = client
        self.process = proc

    def __call__(self, path, **body):
        r = self.client.post(path, json=body)
        if not r.is_success:
            raise RuntimeError((path, r.status_code))
        return r.json()

    def get(self, path):
        r = self.client.get(path)
        r.raise_for_status()
        return r.json()

    @contextmanager
    def chat_events(self, cid):
        with self.client.stream("GET", f"conversations/{cid}/events") as response:
            response.raise_for_status()
            yield (
                json.loads(line.removeprefix("data:"))
                for line in response.iter_lines()
                if line.startswith("data:")
            )

    def start(self, text, key, cid=None, **options):
        cid = cid or self("conversations", **options)["id"]
        return cid, self(f"conversations/{cid}/runs", text=text, request_id=key)["id"]

    def start_trial(self, draft, text="TRIAL", key="trial"):
        return self.start(
            text, key, agent_id=draft["id"], trial_revision=draft["revision"]
        )

    def publish(self, agent, trial_id):
        path = f"agents/{agent}"
        current = self.get(path)
        published = self(
            f"{path}/publish",
            expected_revision=current["revision"],
            trial_task_id=trial_id,
        )
        assert published["published_version"] == current["candidate_version"]
        return published

    def diagnostic(self, tid):
        page = self.get(f"admin/runtime?scope=all&task_id={tid}")
        assert page["dbos_available"] and page["total"] == 1
        (row,) = page["items"]
        assert row["task_id"] == row["execution"]["id"] == tid
        return row

    def tasks(self, cid):
        return self.get(f"conversations/{cid}/tasks")

    def wait(self, cid, tid, target="succeeded", seconds=45):
        def ready():
            t = next(t for t in self.tasks(cid) if t["id"] == tid)
            if t["status"] == target:
                return t
            if t["status"] in ("failed", "succeeded", "expired", "cancelled"):
                raise AssertionError((t["status"], t["error"], target))

        return until(ready, target, seconds)


def service_env(data, model, password, dsn, *, checkout=ROOT):
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(data),
        "PYTHONPATH": str(checkout / "apps/server/src"),
        "ORCHMESH_DATABASE_URL": dsn.replace("postgresql://", "postgresql+psycopg://"),
        "ORCHMESH_DATA_DIR": str(data),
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
        "ORCHMESH_PUBLIC_DNS_URL": "",
        "ORCHMESH_MCP_TRUSTED_ORIGINS": "[]",
        "ORCHMESH_MCP_TRUSTED_TOOLS": "{}",
        "ORCHMESH_MCP_RECEIPT_TOOLS": "{}",
    }


@contextmanager
def api(data, model, password, dsn, *, checkout=ROOT, overrides=None):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = service_env(data, model, password, dsn, checkout=checkout)
    env["ORCHMESH_PORT"] = str(port)
    env.update(overrides or {})
    migrate(env, "upgrade", "head", server=checkout / "apps/server")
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
        cwd=checkout / "apps/server",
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

            yield API(client, proc)
            assert proc.poll() is None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=8)
