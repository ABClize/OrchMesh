"""Run in the app container with ./deploy/compose probe."""

import asyncio
import shutil
import uuid
from pathlib import Path

from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, policy
from orchmesh.platform.sandboxes import stage

COMMAND = """
test ! -e /var/run/docker.sock
test "$PWD" = /workspace
test "$(id -u)" != 0
uname -r
echo '#include <cstdio>' > probe.cpp
echo 'int main() { std::puts("ok"); }' >> probe.cpp
g++ probe.cpp -o probe
./probe
cp probe /tmp/probe
/tmp/probe
"""


async def check() -> None:
    settings = Settings()
    socket = settings.sandbox_socket
    if not socket or not socket.is_socket() or Path("/var/run/docker.sock").exists():
        raise SystemExit("请检查 app 的 runner 连接和 Docker socket 隔离。")
    boxes = Boxes(settings)
    name = "orch-probe-" + uuid.uuid4().hex
    root = settings.data_dir / "grants" / name
    config = policy(settings)
    stage(root, [], [], None, 0)
    attached = None
    try:
        attached = await boxes.acquire(name, None, root, config)
        result = await attached.workspace.run(["sh", "-ec", COMMAND], timeout=30)
        if (
            result.exit_code != 0
            or "gvisor" not in result.stdout
            or not result.stdout.endswith("ok\nok\n")
        ):
            raise SystemExit(f"沙盒检查失败，输出为 {result}")
    finally:
        try:
            proof = await boxes.stop(
                name,
                attached.id if attached else None,
                {"policy": config, "process": attached.process if attached else None},
            )
        finally:
            await boxes.shutdown()
        if not proof or not proof["removed"] or (attached and not proof["exited"]):
            raise SystemExit(f"请核查沙盒 {name} 是否已经退出并删除。")
        shutil.rmtree(root)
    print(result.stdout, end="")


if __name__ == "__main__":
    asyncio.run(check())
