"""Unix-only sandbox operations. No arbitrary host paths, images or engine arguments."""

import asyncio
import fcntl
import json
import os
import re
import stat
import sys
from dataclasses import asdict
from weakref import WeakValueDictionary

from pydantic_ai.workspaces import WorkspaceTimeoutError

from ..config import Settings
from .boxes import policy
from .engine import Engine, docker, identity


class RunnerServer:
    def __init__(self, settings: Settings):
        self.engine = Engine(settings)
        self.locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        self.pending: set[asyncio.Task] = set()

    async def request(self, req: dict) -> dict:
        name = req["name"]
        if not re.fullmatch(r"orch-[a-zA-Z0-9_-]{1,110}", name):
            raise ValueError("Invalid sandbox name")
        action = req["action"]
        engine = self.engine
        process = req.get("process")
        instance = req.get("instance")
        if instance is not None and not re.fullmatch("[a-f0-9]{64}", instance):
            raise ValueError("Invalid instance")
        async with self.locks.setdefault(name, asyncio.Lock()):
            engine_id = await docker("info", "--format", "{{.ID}}")
            if process and (
                process.get("engine") != engine_id
                or (instance and process.get("id") != instance)
            ):
                raise ValueError("Unexpected sandbox identity")
            if action in {"run", "pause"}:
                info = await engine.inspect(name)
                if not info or not process or process != identity(info, engine_id):
                    raise ValueError("Unknown sandbox process")
                cid = info["Id"]
                if action == "pause":
                    if info["State"]["Status"] == "running":
                        await docker("pause", cid)
                    engine.sessions.pop(cid, None)
                    return {}
                if info["State"]["Status"] != "running":
                    raise ValueError("Sandbox unavailable")
                backend = engine.sessions[cid]
            else:
                config = req["config"]
                if config.get("engine") != engine_id:
                    raise ValueError("Docker engine changed")
                if action == "open":
                    if config != policy(engine.settings):
                        raise ValueError("Runner policy differs")
                    try:
                        await docker(
                            "image", "inspect", "--format", "{{.Id}}", config["image"]
                        )
                    except RuntimeError:
                        return {"error": "storage"}
                    return await engine.open(name, instance, config, process)
                if action == "halt":
                    info = await engine.halt(name, instance, process)
                    if not info:
                        return {}
                    proof = (
                        None
                        if info["State"]["Status"] == "created"
                        else identity(info, config["engine"])
                    )
                    return {"id": info["Id"], "process": proof}
                if action == "remove":
                    await engine.remove(name, instance, config["hosts"])
                    return {}
                raise ValueError("Unknown sandbox operation")
        # Never hold the lifecycle lock during a tool. A concurrent revoke
        # must be able to kill the immutable container ID immediately.
        timeout = req["timeout"]
        result = await backend.run(
            req["command"],
            shell=req["shell"],
            env=req["env"],
            timeout=min(float(timeout) if timeout is not None else 60, 300),
        )
        return asdict(result)

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        task = asyncio.current_task()
        assert task
        self.pending.add(task)
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=10)
                if not line:
                    return
                req = json.loads(line)
                if req.get("action") == "run":
                    cmd = asyncio.create_task(self.request(req))
                    eof = asyncio.create_task(reader.read(1))
                    try:
                        await asyncio.wait(
                            [cmd, eof], return_when=asyncio.FIRST_COMPLETED
                        )
                        if not cmd.done():
                            return
                        result = cmd.result()
                    finally:
                        cmd.cancel()
                        eof.cancel()
                        await asyncio.gather(cmd, eof, return_exceptions=True)
                else:
                    result = await self.request(req)
            except WorkspaceTimeoutError:
                result = {"error": "timeout"}
            except Exception as exc:
                # Exception text can contain guest output and private paths.
                print("Sandbox runner:", type(exc).__name__, file=sys.stderr)
                result = {"error": "unavailable"}
            writer.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()
            self.pending.discard(task)


async def serve(settings: Settings, *, child: bool = False):
    path = settings.sandbox_socket
    if not path or not path.is_absolute() or not os.getuid():
        raise RuntimeError("Use a non-root account and absolute sandbox socket path")
    folder = path.parent.stat()
    if folder.st_uid != os.getuid() or stat.S_IMODE(folder.st_mode) != 0o700:
        raise RuntimeError("A private runner socket directory (0700) is required")
    runner = RunnerServer(settings)
    root = runner.engine.data / "grants"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink():
        raise ValueError("Invalid grant directory")
    lock = os.open(root, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        # Serialize a fast worker takeover with a create still in flight.
        for _ in range(150):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Sandbox runner already active")
        if path.is_socket():
            path.unlink()
        async with await asyncio.start_unix_server(
            runner.handle, path, limit=8 * 1024**2
        ) as server:
            path.chmod(0o600)
            if child:
                print("ready", flush=True)
                await asyncio.to_thread(sys.stdin.buffer.read, 1)
            else:
                await server.serve_forever()
        if runner.pending:
            await asyncio.gather(*runner.pending, return_exceptions=True)
        path.unlink(missing_ok=True)
    finally:
        os.close(lock)


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(
        serve(
            Settings(**{"_env_file": None, **json.loads(sys.stdin.buffer.readline())}),
            child=True,
        )
    )
