"""Opt-in smoke test of task-specific HTTPS egress on a real gVisor engine."""

import asyncio
import json
import subprocess
import tempfile
import uuid
from pathlib import Path

from orchmesh.config import Settings
from orchmesh.platform.boxes import Boxes, image_path, policy
from orchmesh.platform.egress import network_name

# Read public metadata, install nothing. Reverse the policy for a fresh task to
# distinguish a rejected connection from an outage of either public service.
HOSTS = {"pypi.org": "/pypi/idna/json", "registry.npmjs.org": "/typescript/latest"}
PROBE = r"""
import http.client,json,socket,ssl,sys
hosts = json.loads(sys.argv[1])
allowed = sys.argv[2]
results = {}
for host,path in hosts.items():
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

# DNS aliases alone must not grant access to a second site on the same relay.
other, = hosts.keys() - {allowed}
with socket.create_connection((allowed,443), timeout=5) as stream:
    try:
        ssl.create_default_context().wrap_socket(stream,server_hostname=other)
    except (ssl.SSLEOFError, ssl.SSLZeroReturnError, ConnectionResetError):
        pass
    else:
        raise AssertionError("Relay accepted a forbidden TLS hostname")

# Datagram connect only asks the kernel to find a route. Never send traffic to
# any host services or cloud metadata endpoints.
for ip in ["169.254.169.254","100.100.100.200","1.1.1.1"]:
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        try:
            sock.connect((ip,443))
        except OSError:
            pass
        else:
            raise AssertionError(f"Unexpected direct route to {ip}")
print(json.dumps(results))
"""


def assert_removed(kind: str, key: str):
    inspected = subprocess.run(
        ["docker", kind, "inspect", key],
        capture_output=True,
        text=True,
        timeout=10,
    )
    error = (
        inspected.stderr.strip()
        .removeprefix("Error response from daemon: ")
        .removeprefix("Error: ")
    )
    assert inspected.returncode and error in {
        f"No such {kind}: {key}",
        f"{kind} {key} not found",
    }, (kind, key, error)


async def check(host: str):
    with tempfile.TemporaryDirectory(prefix="om-net-") as temp:
        data = Path(temp).resolve()
        settings = Settings(
            _env_file=None,
            data_dir=data,
            sandbox_socket=None,
            sandbox_image_dir=image_path(Settings()),
            sandbox_dependency_hosts=[host],
        )
        boxes = Boxes(settings)
        key = "orch-net-" + uuid.uuid4().hex
        root = data / "grants" / key
        for leaf in ("inputs", "seed", "skills"):
            (root / leaf).mkdir(parents=True)
        config = policy(settings)
        attached = None
        try:
            try:
                attached = await boxes.acquire(key, None, root, config)
                await boxes.shutdown()
                boxes = Boxes(settings)
                resumed = await boxes.acquire(
                    key, attached.id, root, config, attached.process
                )
                assert resumed.process == attached.process
                result = await resumed.workspace.run(
                    ["python3", "-I", "-c", PROBE, json.dumps(HOSTS), host], timeout=35
                )
                if result.exit_code:
                    raise RuntimeError(f"Registry probe failed: {result.stderr}")
                status = json.loads(result.stdout)
                expected = {item: 200 if item == host else None for item in HOSTS}
                assert status == expected, (host, status)
            finally:
                if attached:
                    proof = await boxes.stop(
                        key,
                        attached.id,
                        {"process": attached.process, "policy": config},
                    )
                    assert proof and proof["removed"] and proof["exited"]
                    assert_removed("container", proof["process"]["id"])
                else:
                    await boxes.stop(key, None, {"policy": config})
                assert_removed("container", key + "-egress")
                assert_removed("network", network_name(key))
        finally:
            await boxes.shutdown()
        print("PASS HTTPS package boundary, takeover and cleanup", host, status)


async def main():
    for host in HOSTS:
        await check(host)


if __name__ == "__main__":
    asyncio.run(main())
