"""Loopback-only compatibility probe for the pinned releases.
Requires a disposable QEMU guest. See the matching research note. No cloud calls during this probe.
"""

import asyncio
import contextlib
import json
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

import cubesandbox
import e2b
import httpx
from packaging.version import Version
from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.workspaces import (
    CommandResult,
    FileEntry,
    WorkspaceError,
    WorkspaceRef,
    WorkspaceTimeoutError,
)
from pydantic_ai_harness import FileSystem, Shell
from pydantic_ai_harness.e2b_sandbox import E2BSandbox, E2BSandboxBackend

BASE = Path.cwd()
SRC = Path(sys.argv[1]).resolve()
GUEST = int(sys.argv[2])
SIDS = ["a" * 32, "b" * 32]
TOKEN = secrets.token_hex(23)
META = {"cube.master.components.envd.version": "0.5.13"}
MASTER = []


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Master(BaseHTTPRequestHandler):
    """Simulate only scheduling/status. Two synthetic IDs route to the same test envd."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        req = json.loads(
            self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}"
        )
        MASTER.append((self.command, path, req))
        result = {"RequestID": "fake", "ret": {"ret_code": 0, "ret_msg": "ok"}}
        if path == "/cube/sandbox" and self.command == "POST":
            network = req.get("cube_network_config", {}) or {}
            private = (
                network.get("allow_public_traffic", network.get("allowPublicTraffic"))
                is False
            )
            result.update(sandbox_id=SIDS[int(private)], ext_info=META)
            if private:
                result["traffic_access_token"] = TOKEN
            print("CREATE", json.dumps(req)[:860])
        elif path == "/cube/sandbox/info":
            sid = SIDS[int(SIDS[1] in self.path)]
            result["data"] = [
                {
                    "sandbox_id": sid,
                    "status": 1,
                    "host_id": "fixture",
                    "template_id": "omtest",
                    "annotations": META,
                    "containers": [{"name": "sandbox", "status": 1}],
                }
            ]
        elif path not in ("/cube/sandbox", "/cube/sandbox/timeout"):
            self.send_error(404)
            return
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_DELETE = do_GET


NGINX = """
load_module @M/usr/lib/nginx/modules/ndk_http_module.so;
load_module @M/usr/lib/nginx/modules/ngx_http_lua_module.so;
worker_processes 1;
daemon off;
master_process off;
error_log @T/nginx.log info;
pid @T/nginx.pid;
events { worker_connections 256; }
http {
 client_body_temp_path @T/body;
 proxy_temp_path @T/proxy;
 fastcgi_temp_path @T/fast;
 scgi_temp_path @T/scgi;
 uwsgi_temp_path @T/uwsgi;
 lua_package_path '@M/usr/share/lua/5.1/?.lua;@L/?.lua;;';
 lua_shared_dict local_cache 2m;
 init_worker_by_lua_block {
   local cache = ngx.shared.local_cache
   for _, id in ipairs({"@PUB","@PRV"}) do
      cache:set(id..":HostID",false)
      cache:set(id..":HostIP","127.0.0.1")
      cache:set(id..":SandboxIP","127.0.0.1")
      cache:set(id..":49983","@G")
      cache:set(id..":AllowPublicTraffic",id=="@PRV" and "false" or "true")
      cache:set(id..":TrafficAccessToken",id=="@PRV" and "@K" or false)
      cache:set(id..":MaskRequestHost",false)
   end
 }
 log_format test '$status $request_method $uri';
 access_log @T/routes.log test;
 server {
   listen 127.0.0.1:@PORT;
   set $timeout_min 30;
   set $timeout_max 60;
   set $cube_proxy_host_ip "192.0.2.1";
   set $backend_ip "";
   set $backend_port "";
   set $cube_upstream_host "";
   location / {
       rewrite_by_lua_file @L/rewrite_phase.lua;
       proxy_pass http://$backend_ip:$backend_port;
       proxy_set_header Host $cube_upstream_host;
       proxy_http_version 1.1;
       proxy_set_header Connection "";
       proxy_buffering off;
       proxy_request_buffering off;
   }
 }
}
"""


@contextlib.contextmanager
def process(cmd, home, log, env):
    with (home / log).open("wb") as out:
        p = subprocess.Popen(cmd, env=env, cwd=home, stdout=out, stderr=out)
        try:
            yield p
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


def ready(proc, url):
    for _ in range(120):
        if proc.poll() is not None:
            break
        try:
            httpx.get(url, trust_env=False, timeout=0.4)
            return
        except httpx.TransportError:
            time.sleep(0.05)
    raise RuntimeError("test server not ready")


@contextlib.contextmanager
def servers():
    m = BASE / "machine"
    with (
        tempfile.TemporaryDirectory(dir=BASE) as name,
        ThreadingHTTPServer(("127.0.0.1", 0), Master) as ms,
        contextlib.ExitStack() as stack,
    ):
        home = Path(name)
        threading.Thread(target=ms.serve_forever, daemon=True).start()
        stack.callback(ms.shutdown)
        ap, np = port(), port()
        api = f"http://127.0.0.1:{ap}"
        proxy = f"http://127.0.0.1:{np}"
        conf = NGINX
        for k, v in {
            "@PORT": np,
            "@M": m,
            "@T": home,
            "@L": SRC / "CubeProxy/lua",
            "@PUB": SIDS[0],
            "@PRV": SIDS[1],
            "@K": TOKEN,
            "@G": GUEST,
        }.items():
            conf = conf.replace(k, str(v))
        (home / "test.conf").write_text(conf)
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": name,
            "LD_LIBRARY_PATH": str(m / "usr/lib/x86_64-linux-gnu"),
        }
        try:
            ng = stack.enter_context(
                process(
                    [
                        m / "usr/sbin/nginx",
                        "-p",
                        name + "/",
                        "-e",
                        home / "nginx.log",
                        "-c",
                        home / "test.conf",
                    ],
                    home,
                    "ng-start.log",
                    env,
                )
            )
            ready(ng, proxy + "/health")
            cp = stack.enter_context(
                process(
                    [
                        BASE / "cube-api",
                        "--bind",
                        f"127.0.0.1:{ap}",
                        "--cubemaster-url",
                        f"http://127.0.0.1:{ms.server_port}",
                        "--log-dir",
                        name,
                        "--sandbox-domain",
                        "cube.invalid",
                        "--worker-threads",
                        "2",
                    ],
                    home,
                    "api.log",
                    env,
                )
            )
            ready(cp, api + "/health")
            yield api, proxy, home
        except Exception:
            for f in ("ng-start.log", "nginx.log", "routes.log", "api.log"):
                if (home / f).exists():
                    print(f, (home / f).read_text()[-750:].replace(TOKEN, "***"))
            raise


def cap(api, proxy, private=False, wd="/workspace", **kw):
    client = e2b.E2B(
        api_url=api,
        sandbox_url=proxy,
        api_key="test-only",
        validate_api_key=False,
        request_timeout=6,
        retries=0,
        **kw,
    )
    return E2BSandbox(
        client=client,
        template="omtest",
        working_dir=wd,
        allow_internet_access=False,
        sandbox_timeout=300,
        network_options={"allow_public_traffic": False} if private else None,
    )


def cfg(api, proxy):
    return cubesandbox.Config(
        api_url=api,
        api_key="test-only",
        proxy_node_ip="127.0.0.1",
        proxy_port=urlsplit(proxy).port,
        sandbox_domain="cube.invalid",
        request_timeout=6,
    )


def adapted(api, proxy, sid, token):
    # Diagnostic only: E2B deprecates this low-level constructor. No private attribute patches.
    cfg = e2b.ConnectionConfig(
        api_url=api,
        sandbox_url=proxy,
        api_key="test-only",
        validate_api_key=False,
        request_timeout=6,
        retries=0,
        extra_sandbox_headers={
            "E2b-Sandbox-Id": sid,
            "E2b-Sandbox-Port": "49983",
            "E2b-Traffic-Access-Token": token,
        },
    )
    sb = e2b.AsyncSandbox(
        sandbox_id=sid,
        sandbox_domain="cube.invalid",
        envd_version=Version("0.5.13"),
        envd_access_token=None,
        traffic_access_token=token,
        connection_config=cfg,
    )
    return E2BSandboxBackend(sandbox=sb, working_dir="/workspace", sandbox_timeout=300)


def denied(home):
    return (home / "routes.log").read_text().count("403 ")


async def blocked(home, label, op):
    n = denied(home)
    try:
        await op
    except (WorkspaceError, e2b.SandboxException, OSError) as e:
        assert denied(home) > n, str(e)
        print("DENIED", label, type(e).__name__)
        return
    raise AssertionError("expected rejection")


class CubeProbe:
    """Small, trusted-input protocol experiment. No policy, leases, output limits or cancellation fence."""

    def __init__(self, sb):
        self.sb = sb
        self.ref = WorkspaceRef(provider="cube", id=sb.sandbox_id)

    async def working_dir(self):
        return "/workspace"

    async def fs(self, fn, *args, **kw):
        try:
            return await asyncio.to_thread(fn, *args, user="user", **kw)
        except cubesandbox.FilesystemNotFoundError as e:
            raise FileNotFoundError(args[0]) from e

    async def exists(self, path):
        return await self.fs(self.sb.files.exists, path)

    async def read_bytes(self, path):
        try:
            return bytes(await self.fs(self.sb.files.read, path, format="bytes"))
        except OSError as exc:
            if str(exc).endswith(
                f"path '{path}' does not exist"
            ) and not await self.exists(path):
                raise FileNotFoundError(path) from exc
            raise

    async def write_bytes(self, path, data):
        await self.fs(self.sb.files.write, path, data)

    @staticmethod
    def entry(it):
        return FileEntry(
            name=it["name"],
            path=it["path"],
            is_dir=it["type"] == "FILE_TYPE_DIRECTORY",
            size=int(it.get("size", 0)),
        )

    async def stat(self, path):
        return self.entry(await self.fs(self.sb.files.stat, path))

    async def list_dir(self, path):
        return [self.entry(it) for it in await self.fs(self.sb.files.list, path)]

    async def make_dir(self, path):
        await self.fs(self.sb.files.make_dir, path)

    async def remove(self, path):
        await self.fs(self.sb.files.remove, path)

    async def run(self, command, *, shell=False, env=None, timeout=None):
        if isinstance(command, str) != shell:
            raise TypeError("command kind")
        result = await asyncio.to_thread(
            self.sb.commands.run,
            command if shell else shlex.join(command),
            user="user",
            envs=dict(env or {}),
            timeout=timeout,
            cwd=await self.working_dir(),
        )
        return CommandResult(
            exit_code=result.exit_code, stdout=result.stdout, stderr=result.stderr
        )


async def cube_only(sb):
    backend = CubeProbe(sb)
    assert (await backend.run(["id", "-un"])).stdout.strip() == "user"
    prefix = "/workspace/d" + secrets.token_hex(4)
    await backend.make_dir(prefix)
    assert (await backend.stat(prefix)).is_dir
    await backend.write_bytes(prefix + "/b", bytes(range(256)))
    assert await backend.read_bytes(prefix + "/b") == bytes(range(256))
    assert (await backend.list_dir(prefix))[0].size == 256
    await backend.remove(prefix + "/b")
    assert not await backend.exists(prefix + "/b")
    await backend.remove(prefix)
    print("CUBE dirs/binary/non-root OK")
    path = await six(backend)
    test = await backend.run(["sh", "-c", "echo diagnostic >&2; exit 7"], timeout=5)
    assert test.exit_code == 7 and "diagnostic" in test.stderr
    late = "native" + secrets.token_hex(4)
    try:
        r = await backend.run(
            ["sh", "-c", f"echo start > {late}.start; sleep 1.3; echo late > {late}"],
            timeout=0.45,
        )
        status = f"returned {r.exit_code}"
    except (RuntimeError, httpx.TimeoutException) as e:
        status = type(e).__name__ + " " + str(e)[:112]
    await asyncio.sleep(1.6)
    assert await backend.exists("/workspace/" + late + ".start")
    print(
        "CUBE timeout",
        status,
        "late marker:",
        await backend.exists("/workspace/" + late),
    )
    return path


async def six(backend):
    path = "file" + secrets.token_hex(4) + ".txt"
    calls = [
        ("write_file", {"path": path, "content": "apple\n"}),
        ("edit_file", {"path": path, "old_text": "apple", "new_text": "pear"}),
        ("read_file", {"path": path}),
        ("find_files", {"pattern": path}),
        ("grep", {"pattern": "pear"}),
        ("run_command", {"command": "cat " + path}),
    ]

    def model(messages, info):
        assert {t.name for t in info.function_tools} == {n for n, _ in calls}
        parts = [p for m in messages for p in m.parts]
        seen = [str(p.content) for p in parts if isinstance(p, ToolReturnPart)]
        i = len(seen)
        if i:
            print("TOOL", calls[i - 1][0], seen[-1][:145].strip())
        if i == len(calls):
            assert (
                "pear" in seen[2]
                and path in seen[3]
                and path in seen[4]
                and "pear" in seen[5]
            ), seen
            return ModelResponse(parts=[TextPart("ok")])
        assert i == 0 or isinstance(parts[-1], ToolReturnPart), str(parts[-1])
        name, args = calls[i]
        return ModelResponse(parts=[ToolCallPart(name, args, tool_call_id=f"t{i}")])

    agent = Agent(
        FunctionModel(model),
        capabilities=[
            FileSystem(tools=[n for n, _ in calls[:-1]]),
            Shell(tools=["run_command"]),
        ],
    )
    assert (await agent.run("six", workspace=backend)).output == "ok"
    assert (await backend.read_bytes("/workspace/" + path)).strip() == b"pear"
    return path


async def worker():
    api, proxy, home, sid, token, path = json.load(sys.stdin)
    home = Path(home)
    # Only the original secret crosses the pipe. The worker has no inherited SDK clients.
    ref = WorkspaceRef(provider="e2b", id=sid)
    attached = cap(
        api, proxy, True, headers={"E2b-Traffic-Access-Token": token}
    ).backend(ref)
    raw = await attached.get_sandbox()
    assert not raw.traffic_access_token
    await blocked(
        home, "E2B connect with API headers", attached.read_bytes("/workspace/" + path)
    )
    cube = cubesandbox.Sandbox.connect(sid, timeout=300, config=cfg(api, proxy))
    assert not cube.traffic_access_token
    await blocked(
        home,
        "Cube connect",
        asyncio.to_thread(cube.files.read, "/workspace/" + path, user="user"),
    )
    restored = cubesandbox.Sandbox(
        data={
            "sandboxID": cube.sandbox_id,
            "domain": cube.domain,
            "templateID": cube.template_id,
            "trafficAccessToken": token,
        },
        config=cfg(api, proxy),
    )
    assert restored.files.read("/workspace/" + path, user="user").strip() == "pear"
    assert (
        restored.commands.run("cat /workspace/" + path, user="user").stdout.strip()
        == "pear"
    )
    print("CUBE restored read+run OK")
    bridge = adapted(api, proxy, sid, token)
    assert (await bridge.read_bytes("/workspace/" + path)).strip() == b"pear"
    assert (await bridge.run(["cat", path], timeout=5)).stdout.strip() == "pear"
    print("E2B restored read+run OK")


async def cancelled(label, backend):
    stem = "/workspace/cancel" + secrets.token_hex(5)
    job = asyncio.create_task(
        backend.run(
            ["sh", "-c", f"echo start > {stem}.start; sleep 1.5; echo late > {stem}"],
            timeout=6,
        )
    )
    for _ in range(50):
        if await backend.exists(stem + ".start"):
            break
        await asyncio.sleep(0.03)
    else:
        raise AssertionError("no start marker")
    job.cancel()
    try:
        await job
    except asyncio.CancelledError:
        pass
    else:
        raise AssertionError("expected cancellation")
    await asyncio.sleep(1.9)
    wrote = await backend.exists(stem)
    print("CANCEL", label, "late write:", wrote)
    return wrote


async def run(api, proxy, home):
    print(
        {
            pkg: version(pkg)
            for pkg in ("pydantic-ai-harness", "pydantic-ai-slim", "e2b", "cubesandbox")
        }
    )
    public = cap(api, proxy)

    def chat(messages, info):
        assert any(m == "POST" and p == "/cube/sandbox" for m, p, _ in MASTER)
        return ModelResponse(parts=[TextPart("chat")])

    agent = Agent(
        FunctionModel(chat), capabilities=[public, FileSystem(tools=["read_file"])]
    )
    assert (await agent.run("chat")).output == "chat"
    print("E2B with FileSystem: CREATE before first model call")
    backend = public.get_workspace(None, ref=None)
    assert backend.ref is None and await backend.working_dir() == "/workspace"
    assert (await backend.run(["echo", "smoke"], timeout=5)).stdout == "smoke\n"
    await backend.write_bytes("/workspace/demo.txt", b"done")
    assert await backend.read_bytes("/workspace/demo.txt") == b"done"
    attached = public.backend(backend.ref)
    assert await attached.read_bytes("/workspace/demo.txt") == b"done"
    await public.destroy(backend.ref)
    assert any(m == "DELETE" for m, p, r in MASTER)
    print("E2B default create/write/read/run/reconnect/delete request OK")
    private = cap(api, proxy, True).get_workspace(None, ref=None)
    await blocked(home, "E2B create+mkdir", private.get_sandbox())
    assert private.ref.id == SIDS[1]
    raw = (
        await cap(api, proxy, True, wd=None).get_workspace(None, ref=None).get_sandbox()
    )
    assert (
        raw.traffic_access_token == TOKEN
        and "E2b-Traffic-Access-Token" not in raw.connection_config.sandbox_headers
    )
    print("E2B private token present; absent from data headers")
    await blocked(
        home,
        "E2B native command",
        raw.commands.run("echo smoke", user="user", timeout=4),
    )
    await blocked(
        home,
        "incorrect token",
        adapted(api, proxy, SIDS[1], "wrong").read_bytes("/workspace/demo.txt"),
    )
    mount = json.dumps(
        [
            {
                "hostPath": "/data/shared/testfixture",
                "mountPath": "/workspace",
                "readOnly": False,
            }
        ]
    )
    native = cubesandbox.Sandbox.create(
        template="omtest",
        timeout=300,
        network={"allow_public_traffic": False},
        metadata={"host-mount": mount, "operation": "probe"},
        allow_internet_access=False,
        config=cfg(api, proxy),
    )
    assert native.traffic_access_token == TOKEN
    native.files.write("/workspace/native.txt", "native", user="user")
    assert (
        native.commands.run("cat /workspace/native.txt", user="user").stdout.strip()
        == "native"
    )
    print("CUBE private SDK write+run OK")
    creates = [r for m, p, r in MASTER if m == "POST" and p == "/cube/sandbox"]
    assert all(
        r["cube_network_config"]["allowInternetAccess"] is False for r in creates
    )
    assert all(
        r["cube_network_config"]["allowPublicTraffic"] is False for r in creates[2:]
    )
    assert creates[0]["auto_pause"] and mount in creates[-1]["annotations"].values()
    bridge = adapted(api, proxy, native.sandbox_id, native.traffic_access_token)
    assert await bridge.read_bytes("/workspace/native.txt") == b"native"
    print("Pydantic AI via E2B")
    await six(bridge)
    print("Pydantic AI via Cube SDK")
    path = await cube_only(native)
    res = await bridge.run(["sh", "-c", "echo diagnostic >&2; exit 7"], timeout=5)
    assert res.exit_code == 7 and "diagnostic" in res.stderr
    print("NONZERO OK")
    late = "late" + secrets.token_hex(4)
    try:
        await bridge.run(
            ["sh", "-c", "echo start; sleep 1.3; echo late > " + late], timeout=0.45
        )
    except WorkspaceTimeoutError as e:
        assert "start" in e.stdout
        await asyncio.sleep(1.6)
        assert not await bridge.exists("/workspace/" + late)
        print("TIMEOUT no late marker OK")
    else:
        raise AssertionError("expected timeout")
    assert not await cancelled("E2B", bridge)
    assert await cancelled("Cube to_thread", CubeProbe(native)), (
        "late-write reproduction changed"
    )
    await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-u", __file__, str(SRC), str(GUEST), "worker"],
        input=json.dumps(
            [
                api,
                proxy,
                str(home),
                native.sandbox_id,
                native.traffic_access_token,
                path,
            ]
        ),
        text=True,
        check=True,
        timeout=40,
    )
    print("MASTER", [(m, p) for m, p, _ in MASTER])
    assert len(creates) == len(
        [1 for m, p, _ in MASTER if m == "POST" and p == "/cube/sandbox"]
    )
    print("PASS: observations reproduced including expected failures")


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[3] == "worker":
        asyncio.run(worker())
    else:
        with servers() as args:
            asyncio.run(run(*args))
