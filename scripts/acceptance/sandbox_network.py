"""Opt-in live HTTPS smoke test for both directions of the package-host allowlist."""

import asyncio
import json
import tempfile
import uuid
from pathlib import Path

from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, image_path, policy, still_running

# Read public metadata, install nothing. Reverse the policy for a fresh box to
# distinguish a rejected connection from an outage of either public service.
HOSTS = {"pypi.org": "/pypi/idna/json", "registry.npmjs.org": "/typescript/latest"}
PROBE = r"""
import http.client,json,sys
results = {}
for host,path in json.loads(sys.argv[1]).items():
    connection = http.client.HTTPSConnection(host, timeout=10)
    try:
        connection.request("GET",path, headers={"User-Agent":"OrchMesh probe"})
        response = connection.getresponse()
        results[host] = response.status
        response.read(512)
    except (OSError,http.client.HTTPException):
        results[host] = None
    finally:
        connection.close()
print(json.dumps(results))
"""


async def check():
    with tempfile.TemporaryDirectory(prefix="om-net-") as temp:
        data = Path(temp)
        settings = Settings(
            _env_file=None, data_dir=data, sandbox_image_dir=image_path(Settings())
        )
        boxes = Boxes(settings)
        try:
            for host in HOSTS:
                key = "orchmesh-net-" + uuid.uuid4().hex
                root = data / "grants" / key
                for leaf in ("inputs", "seed", "skills"):
                    (root / leaf).mkdir(parents=True)
                config = policy(
                    settings.model_copy(update={"sandbox_dependency_hosts": [host]})
                )
                try:
                    attached = await boxes.acquire(key, None, root, config)
                    result = await attached.workspace.run(
                        ["python3", "-I", "-c", PROBE, json.dumps(HOSTS)], timeout=35
                    )
                    if result.exit_code:
                        raise RuntimeError("Registry probe could not finish")
                    status = json.loads(result.stdout)
                    expected = {item: 200 if item == host else None for item in HOSTS}
                    assert status == expected, (host, status)
                    print("PASS HTTPS package boundary", host, status)
                finally:
                    proof = await boxes.stop(key, None, {})
                    assert (
                        proof
                        and proof["removed"]
                        and proof["exited"]
                        and not still_running(proof["process"])
                    )
        finally:
            await boxes.shutdown()


if __name__ == "__main__":
    asyncio.run(check())
