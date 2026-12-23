"""Opt-in local gVisor workload. Use an isolated test engine with spare memory."""

import asyncio
import json
import secrets
import statistics
import tempfile
import time
from pathlib import Path

from harness import api, model_server
from postgres import connect, database
from pydantic_ai.workspaces import WorkspaceUnavailableError

from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, image_path, policy
from orchmesh.platform.engine import docker
from orchmesh.platform.sandboxes import stage

WORK = r"""
import subprocess, sys, zipfile
from pathlib import Path
assert Path('tag').read_text() == sys.argv[1]
assert subprocess.check_output(['node','-p','6*7']).strip() == b'42'
Path('main.cc').write_text('int main() {return 0;}')
subprocess.run(['g++','main.cc','-o','check'],check=True)
subprocess.run(['./check'],check=True)
for i in range(1000):
    Path(f'{i}.txt').write_bytes((str(i)+'-sample').encode() * 128)
with zipfile.ZipFile('archive.zip','w',zipfile.ZIP_DEFLATED) as z:
    for path in Path('.').glob('*.txt'):
        z.write(path)
with zipfile.ZipFile('archive.zip') as z:
    assert len(z.infolist()) == 1000 and z.testzip() is None
print(subprocess.check_output(['du','-sk','.']).split()[0].decode())
"""


async def batch(data, app, db, count):
    settings = Settings(
        _env_file=None,
        data_dir=data,
        sandbox_socket=None,
        sandbox_image_dir=image_path(Settings()),
        sandbox_memory_mib=512,
        sandbox_dependency_hosts=[],
    )
    boxes = Boxes(settings)
    config = policy(settings)
    names = ["orch-load-" + secrets.token_hex(12) for _ in range(count)]
    api_ms, db_ms = [], []

    async def open_box(name):
        root = data / "grants" / name
        stage(root, [], [], None, 0)
        box = await boxes.acquire(name, None, root, config)
        result = await box.workspace.run(
            ["sh", "-ec", 'test ! -e tag && printf %s "$1" >tag', "sh", name]
        )
        assert result.exit_code == 0

    async def workload(name):
        result = await boxes.handles[name].workspace.run(
            ["python3", "-I", "-c", WORK, name], timeout=60
        )
        assert result.exit_code == 0, result.stderr
        return int(result.stdout)

    async def check_limit():
        # Bounded, single allocation in one disposable sandbox. Depending on
        # the engine either just this command or its entire sandbox may die.
        victim, peer = [boxes.handles[name] for name in names[:2]]
        try:
            result = await victim.workspace.run(
                ["python3", "-I", "-c", "bytearray(544 * 1024**2)"], timeout=20
            )
        except WorkspaceUnavailableError:
            # The exec connection can break before Docker records OOMKilled.
            async with asyncio.timeout(10):
                while True:
                    killed = await docker(
                        "container",
                        "inspect",
                        "--format",
                        "{{.State.OOMKilled}} {{.State.Status}}",
                        victim.id,
                    )
                    if killed == "true exited":
                        break
                    await asyncio.sleep(0.1)
        else:
            assert result.exit_code in (137, -9) or "MemoryError" in result.stderr, (
                result
            )
        check = await peer.workspace.run(["cat", "tag"], timeout=10)
        assert check.exit_code == 0 and check.stdout == names[1]
        await asyncio.to_thread(app.get, "me")
        await asyncio.to_thread(db.execute, "SELECT 1")
        print("PASS memory limit, peer workspace, API and SQL", flush=True)

    async def close_box(name):
        box = boxes.handles.get(name)
        evidence = {"policy": config, "process": box.process if box else None}
        proof = await boxes.stop(name, box.id if box else None, evidence)
        assert proof and proof["removed"] and (not box or proof["exited"])

    async def observe():
        while True:
            start = time.perf_counter()
            await asyncio.to_thread(app.get, "me")
            api_ms.append((time.perf_counter() - start) * 1000)
            start = time.perf_counter()
            await asyncio.to_thread(db.execute, "SELECT 1")
            db_ms.append((time.perf_counter() - start) * 1000)
            await asyncio.sleep(0.1)

    async with asyncio.TaskGroup() as tg:
        observer = tg.create_task(observe())
        try:
            start = time.perf_counter()
            async with asyncio.TaskGroup() as opening:
                for name in names:
                    opening.create_task(open_box(name))
            opened = time.perf_counter()
            async with asyncio.TaskGroup() as running:
                stats = running.create_task(
                    docker("stats", "--no-stream", "--format", "{{json .}}", *names)
                )
                jobs = [running.create_task(workload(name)) for name in names]
            sampled = time.perf_counter()
            if count == 4:
                await check_limit()
        finally:
            closing = time.perf_counter()
            try:
                async with asyncio.TaskGroup() as stopping:
                    for name in names:
                        stopping.create_task(close_box(name))
            finally:
                await boxes.shutdown()
                observer.cancel()
    ended = time.perf_counter()
    readings = [json.loads(line) for line in stats.result().splitlines()]
    assert len(readings) == count

    def latency(samples):
        return [round(v, 2) for v in (statistics.median(samples), max(samples))]

    print(
        json.dumps(
            dict(
                tasks=count,
                startup_s=round(opened - start, 2),
                work_and_sample_s=round(sampled - opened, 2),
                cleanup_s=round(ended - closing, 2),
                workspace_kib=[job.result() for job in jobs],
                memory_sample=[row["MemUsage"] for row in readings],
                pids_sample=[row["PIDs"] for row in readings],
                api_ms=latency(api_ms),
                sql_ms=latency(db_ms),
                samples=len(db_ms),
            )
        ),
        flush=True,
    )


def main():
    with tempfile.TemporaryDirectory() as temp, database() as pg:
        data = Path(temp).resolve()
        dsn, db = connect(*pg)
        with (
            db,
            model_server(None) as model,
            api(data, model, secrets.token_urlsafe(20), dsn) as app,
        ):
            for count in (1, 2, 4):
                asyncio.run(batch(data, app, db, count))


if __name__ == "__main__":
    main()
