"""Exercise the production worker and official policies with a local fake model."""

import asyncio
import hashlib
import json
import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import Mock

import pytest
from conftest import authenticated

from orchmesh.config import ModelProfile, Settings
from orchmesh.platform.sandbox import command


@asynccontextmanager
async def model_server(tool="probe_wait", *, sequence=None):
    requests = []

    async def serve(reader, writer):
        try:
            header = (await reader.readuntil(b"\r\n\r\n")).decode()
            length = next(
                int(line.split(":", 1)[1])
                for line in header.splitlines()
                if line.lower().startswith("content-length:")
            )
            request = json.loads(await reader.readexactly(length))
            requests.append(request)
            index = len(requests) - 1
            if sequence is None:
                call = tool is not None and not any(
                    m["role"] == "tool" for m in request["messages"]
                )
                name, arguments = tool, {}
            else:
                call = index < len(sequence)
                name, arguments = sequence[index] if call else (None, {})
            delta = (
                {
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": f"probe-call-{index}" if sequence else "probe-call",
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": json.dumps(arguments),
                            },
                        }
                    ]
                }
                if call
                else {"content": "POLICY_OK"}
            )
            chunks = [
                {
                    "id": "test",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                },
                {
                    "id": "test",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": "tool_calls" if call else "stop",
                        }
                    ],
                },
            ]
            body = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
            body += "data: [DONE]\n\n"
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
                + f"Content-Length: {len(body.encode())}\r\n".encode()
                + b"Connection: close\r\n\r\n"
                + body.encode()
            )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    async with server:
        yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1", requests


async def worker_probe(
    root,
    url,
    spec,
    reply=None,
    model_capacity=None,
    mcps=None,
    task_id="policy-task",
    prompt_parts=None,
):
    runtime = Settings(_env_file=None).runtime_dir
    environment = {
        k: v
        for k, v in os.environ.items()
        if "proxy" not in k.lower() and not k.startswith("ORCHMESH_")
    }
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(runtime / "task-worker.mjs"),
        cwd=runtime,
        env=environment,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )
    packets = []
    config = {
        "task": task_id,
        "sessionId": "policy-session",
        "root": str(root),
        "version": "policy-probe",
        "prompt": "Run the probe",
        "promptParts": prompt_parts or [],
        "skills": [],
        "mcps": mcps or [],
        "tools": [spec],
        "reasoning": "default",
        "web": False,
        "model": {
            "provider": "project",
            "id": "policy-probe",
            "api": "openai-completions",
            "base_url": url,
            **(model_capacity or {}),
        },
        "key": "fake-test-only",
    }
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write((json.dumps({"config": config}) + "\n").encode())
    await proc.stdin.drain()

    async def consume():
        async for line in proc.stdout:
            packet = json.loads(line)
            packets.append(packet)
            if packet["type"] == "scope" or packet["type"] == "tool" and reply:
                value = True if packet["type"] == "scope" else reply
                proc.stdin.write(
                    (json.dumps({"id": packet["id"], "result": value}) + "\n").encode()
                )
                await proc.stdin.drain()
        return await proc.wait()

    try:
        async with asyncio.timeout(5):
            code = await consume()
        error = (await proc.stderr.read()).decode()
        assert code == 0, error + json.dumps(packets)
        return packets
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def test_followup_refreshes_system_sections_and_removes_missing_sources(tmp_path):
    stable = {"name": "orchmesh-platform", "text": "PLATFORM_{{literal}}"}
    optional = {"name": "orchmesh-memory", "text": "PRIVATE_OLD_MEMORY"}
    spec = {"name": "probe_wait", "description": "Probe", "parameters": {}}
    async with model_server(None) as (url, requests):
        for index, parts in enumerate(([stable, optional], [stable], [stable])):
            packets = await worker_probe(
                tmp_path, url, spec, task_id=f"prompt-{index}", prompt_parts=parts
            )
            assert packets[-1]["phase"] == "completed"
            messages = requests[index]["messages"]
            assert messages[0]["role"] == "system"
            assert stable["text"] in str(messages[0]["content"])
            assert str(messages).count(stable["text"]) == 1
            assert (optional["text"] in str(messages)) == (index == 0)
            # Plain chat has no filesystem provider or active working directory.
            assert "Current working directory" not in str(messages)
            assert len([m for m in messages if m["role"] == "assistant"]) == index
            if index == 2:
                assert not any(
                    e["type"] == "system/message" for e in packets[-1]["events"]
                )


async def test_worker_enforces_declared_tool_deadline_and_propagates_cancel(tmp_path):
    async with model_server() as (url, requests):
        packets = await worker_probe(
            tmp_path,
            url,
            {
                "name": "probe_wait",
                "description": "Wait for a slow platform operation",
                "parameters": {},
                "timeoutMs": 40,
            },
        )
    assert len(requests) == 2
    assert any(p["type"] == "tool_cancel" and p["id"] == "probe-call" for p in packets)
    results = [
        p["event"]
        for p in packets
        if p["type"] == "event" and p["event"]["type"] == "tool/result"
    ]
    assert "TOOL_TIMEOUT" in json.dumps(results)
    assert any(p["type"] == "result" and p["phase"] == "completed" for p in packets)


async def test_production_worker_spills_large_result_without_exposing_host_path(
    tmp_path,
):
    async with model_server() as (url, requests):
        packets = await worker_probe(
            tmp_path,
            url,
            {
                "name": "probe_wait",
                "description": "Return a large result",
                "parameters": {},
            },
            reply={"large": "tool result body " * 30000},
        )
    assert len(requests) == 2
    result = next(m for m in requests[-1]["messages"] if m["role"] == "tool")
    assert "tool-output:" in result["content"]
    assert "read_tool_output" in result["content"]
    assert str(tmp_path) not in result["content"]
    assert len(result["content"]) < 100000
    assert any(
        p["type"] == "event" and p["event"]["type"] == "plugin:orchmesh/tool-output"
        for p in packets
    )


@pytest.mark.parametrize(
    "scenario", ["pressure", "overflow", "files", "output", "repeat", "pruner"]
)
async def test_official_runtime_policy_contract(tmp_path, scenario):
    runtime = Settings(_env_file=None).runtime_dir
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(Path(__file__).parent / "fixtures/runtime_policies_probe.mjs"),
        str(runtime),
        str(tmp_path),
        scenario,
        cwd=runtime,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(proc.communicate(), 20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, error.decode() + output.decode()
    assert json.loads(output)["ok"]


@pytest.mark.parametrize("cancel", [False, True])
async def test_sandbox_commands_kill_process_group_on_deadline_or_cancel(
    tmp_path, cancel
):
    marker = tmp_path / "pid"
    code = (
        "import os,time;from pathlib import Path;"
        f"Path({str(marker)!r}).write_text(str(os.getpid()));time.sleep(60)"
    )
    task = asyncio.create_task(command(sys.executable, "-c", code, timeout=0.3))
    if cancel:
        while not marker.exists():
            await asyncio.sleep(0.01)
        task.cancel()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await task
    assert marker.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)


async def admitted(app, url):
    manager = app.state.manager
    manager.settings.models = [
        ModelProfile(
            key="policy-test",
            name="Policy test",
            id="policy-probe",
            base_url=url,
            api_key="fake-test-only",
            reasoning_efforts={},
        )
    ]
    manager.client = Mock()
    client = await authenticated(app)
    try:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        return manager, await manager.admit(owner, cid, "POLICY TEST", "policy-request")
    finally:
        await client.aclose()


async def test_platform_handler_receives_worker_cancellation(app, monkeypatch):
    from orchmesh.platform import tools

    cancelled = asyncio.Event()

    async def blocked(*_args):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(
        tools,
        "definitions",
        lambda *_a, **_k: [
            {
                "name": "probe_wait",
                "description": "Slow operation",
                "parameters": {},
                "timeoutMs": 40,
            }
        ],
    )
    monkeypatch.setattr(tools, "invoke", blocked)
    async with model_server() as (url, requests):
        manager, task_id = await admitted(app, url)
        monkeypatch.setattr(manager.sandboxes, "release", no_release)
        async with asyncio.timeout(5):
            result = await manager.run(task_id, False, None)
    assert result["phase"] == "completed"
    assert len(requests) == 2
    assert cancelled.is_set()
    assert task_id not in manager.live


@pytest.mark.parametrize("expected_failure", [True, False])
async def test_platform_tool_error_details_reach_the_model_safely(
    app, monkeypatch, expected_failure
):
    from orchmesh.platform import tools
    from orchmesh.platform.tool_errors import PlatformToolError

    marker = "private-internal-error-detail"

    async def fail(*_args):
        if expected_failure:
            raise PlatformToolError(
                "SKILL_NOT_FOUND_IN_SCOPE", "请核对完整 ID，或用 name 指定准确名称。"
            )
        raise RuntimeError(marker)

    monkeypatch.setattr(
        tools,
        "definitions",
        lambda *_a, **_k: [
            {"name": "probe_wait", "description": "Error probe", "parameters": {}}
        ],
    )
    monkeypatch.setattr(tools, "invoke", fail)
    async with model_server() as (url, requests):
        manager, task_id = await admitted(app, url)
        monkeypatch.setattr(manager.sandboxes, "release", no_release)
        async with asyncio.timeout(5):
            result = await manager.run(task_id, False, None)
    assert result["phase"] == "completed"
    reply = next(m for m in requests[1]["messages"] if m["role"] == "tool")
    if expected_failure:
        assert "SKILL_NOT_FOUND_IN_SCOPE" in reply["content"]
        assert "核对完整 ID" in reply["content"]
    else:
        assert "Platform operation failed" in reply["content"]
    assert marker not in json.dumps(requests)
    log = (manager.settings.data_dir / "logs/orchmesh.log").read_text()
    assert "task.tool_failed" in log and marker not in log


async def test_explicit_model_capacity_reaches_the_native_request(tmp_path):
    capacity = {"context_window": 8192, "max_output_tokens": 1024}
    profile = ModelProfile(
        key="capacity",
        name="Capacity",
        id="policy-probe",
        base_url="http://example.invalid",
        api_key="unused",
        **capacity,
    )
    snapshot = profile.snapshot("default")
    assert all(snapshot[k] == v for k, v in capacity.items())
    async with model_server() as (url, requests):
        await worker_probe(
            tmp_path,
            url,
            {
                "name": "probe_wait",
                "description": "A short read",
                "parameters": {},
            },
            reply={"ok": True},
            model_capacity=capacity,
        )
    assert (
        requests[0].get("max_tokens") or requests[0].get("max_completion_tokens")
    ) == 1024
    with pytest.raises(ValueError, match="输出上限"):
        ModelProfile.model_validate(
            {
                **profile.model_dump(),
                "max_output_tokens": 8192,
            }
        )


async def no_release(_task_id):
    pass


async def test_uncooperative_platform_cleanup_retains_admission_ownership(
    app, monkeypatch
):
    from orchmesh.platform import tools

    release = asyncio.Event()
    cancelled = asyncio.Event()

    async def blocked(*_args):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()
        return {"finished": True}

    monkeypatch.setattr(
        tools,
        "definitions",
        lambda *_a, **_k: [
            {
                "name": "probe_wait",
                "description": "Uncooperative operation",
                "parameters": {},
            }
        ],
    )
    monkeypatch.setattr(tools, "invoke", blocked)
    async with model_server() as (url, _requests):
        manager, task_id = await admitted(app, url)
        manager.settings.run_timeout = 1
        monkeypatch.setattr(manager.sandboxes, "release", no_release)
        try:
            async with asyncio.timeout(6):
                with pytest.raises(TimeoutError):
                    await manager.run(task_id, False, None)
            assert cancelled.is_set()
            assert task_id in manager.live
            assert task_id in manager.cleanup_pending
        finally:
            release.set()
            async with asyncio.timeout(2):
                while task_id in manager.live:
                    await asyncio.sleep(0.01)
        assert task_id not in manager.cleanup_pending


async def test_external_deadline_kills_a_blocked_node_loop(app, tmp_path, monkeypatch):
    manager, task_id = await admitted(app, "https://example.invalid/v1")
    runtime = tmp_path / "blocked-runtime"
    runtime.mkdir()
    marker = tmp_path / "worker-pid"
    (runtime / "task-worker.mjs").write_text(
        'import{writeFileSync}from"node:fs";'
        f"writeFileSync({json.dumps(str(marker))},String(process.pid));while(true){{}}"
    )
    manager.settings.runtime_dir = runtime
    manager.settings.run_timeout = 1
    released = []

    async def release(identifier):
        released.append(identifier)

    monkeypatch.setattr(manager.sandboxes, "release", release)
    async with asyncio.timeout(5):
        with pytest.raises(TimeoutError):
            await manager.run(task_id, False, None)
    assert marker.exists()
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)
    assert released == []  # A failed worker segment can still be recovered.
    import inspect

    import orchmesh.platform.engine as engine_module

    monkeypatch.setattr(engine_module, "_engine", manager)
    await inspect.unwrap(engine_module.mark_failed)(task_id, timed_out=True)
    assert released == [task_id]
    assert task_id not in manager.live


@pytest.mark.parametrize(
    "case", ["legacy", "changed", "current", "label", "workspace", "readonly"]
)
async def test_recovery_rebinds_only_owned_task_with_stale_helper(
    tmp_path, monkeypatch, case
):
    from orchmesh.platform import sandbox

    modules = tmp_path / "runtime/node_modules"
    helper = modules / "@deepseek-ai/dsh-ssh/lib/helper.js"
    helper.parent.mkdir(parents=True)
    helper.write_text("current helper")
    boxes = sandbox.Sandboxes(
        Settings(_env_file=None, data_dir=tmp_path, runtime_dir=modules.parent)
    )
    task = Mock(id="sample", parent_id="root")
    work = boxes.workspace(task)
    work.mkdir(parents=True)
    (work / "keep.txt").write_text("durable")
    calls = []

    async def fake(*args, **kwargs):
        calls.append(args)
        if args[:2] == ("docker", "ps"):
            return boxes.name(task.id)
        if args[:2] == ("docker", "inspect"):
            labels = {
                "orchmesh.task": "false" if case == "label" else "true",
                "orchmesh.workspace": hashlib.sha256(str(work).encode()).hexdigest(),
            }
            if case == "current":
                labels["orchmesh.helper"] = hashlib.sha256(
                    helper.read_bytes()
                ).hexdigest()
            elif case == "changed":
                labels["orchmesh.helper"] = "old"
            mount = {
                "Destination": "/workspace",
                "Type": "bind",
                "Source": str(tmp_path if case == "workspace" else work),
                "RW": case != "readonly",
            }
            return json.dumps(["owned-id", labels, [mount]])
        return ""

    monkeypatch.setattr(sandbox, "command", fake)
    if case in ("label", "workspace", "readonly"):
        with pytest.raises(RuntimeError, match="owner"):
            await boxes.start(task)
        assert not any(c[1] in ("rm", "start", "run") for c in calls)
        return
    remote, _ = await boxes.start(task)
    assert (work / "keep.txt").read_text() == "durable"
    if case == "current":
        assert ("docker", "start", "owned-id") in calls
        assert not any(c[1] in ("rm", "run") for c in calls)
    else:
        assert ("docker", "rm", "-f", "owned-id") in calls
        run = next(c for c in calls if c[:2] == ("docker", "run"))
        assert "orchmesh.helper=" + remote["hash"] in run
        assert f"type=bind,src={work},dst=/workspace" in run
