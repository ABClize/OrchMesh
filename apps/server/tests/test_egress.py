"""HTTPS forwarding must not authorize an address based on a DNS alias alone."""

import asyncio
import json
import runpy
import ssl

import pytest

from orchmesh.config import ROOT
from orchmesh.platform import egress, engine

OWNER = "a" * 64
IMAGE = "sha256:" + "c" * 64

read_hello = runpy.run_path(str(ROOT / "deploy/egress.py"))["read_hello"]


def client_hello(host):
    output = ssl.MemoryBIO()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    client = tls.wrap_bio(ssl.MemoryBIO(), output, server_hostname=host)
    with pytest.raises(ssl.SSLWantReadError):
        client.do_handshake()
    return output.read()


async def test_tls_hello_selects_only_an_explicitly_pinned_destination():
    hello = client_hello("pypi.org")
    reader = asyncio.StreamReader()
    reader.feed_data(hello[:8])
    asyncio.get_running_loop().call_soon(reader.feed_data, hello[8:])
    ip, data = await read_hello(reader, {"pypi.org": "151.101.64.223"})
    assert ip == "151.101.64.223"
    assert data == hello


@pytest.mark.parametrize(
    "request_data",
    [
        b"",
        b"CONNECT pypi.org:443 HTTP/1.0\r\n\r\n",
        client_hello("pypi.org")[:16],
        client_hello("files.pypi.org"),
        client_hello("pypi.org.example.com"),
        client_hello("127.0.0.1"),
        client_hello(None),
    ],
)
async def test_relay_refuses_unlisted_or_missing_sni(request_data):
    reader = asyncio.StreamReader()
    reader.feed_data(request_data)
    reader.feed_eof()
    with pytest.raises(ValueError):
        await read_hello(reader, {"pypi.org": "151.101.64.223"})


@pytest.mark.parametrize("kind", ["network", "container"])
async def test_cleanup_refuses_unowned_resources(monkeypatch, kind):
    async def docker(what, action, resource):
        assert action == "inspect"
        if what != kind:
            raise engine.Missing()
        return '[{"Name":"orch-test-net","Labels":{},"Config":{"Labels":{}}}]'

    monkeypatch.setattr(engine, "docker", docker)
    with pytest.raises(ValueError, match="unrelated"):
        await egress.cleanup("orch-test", OWNER)


async def test_unreachable_engine_does_not_imply_network_removed(monkeypatch):
    async def docker(*args):
        raise RuntimeError("unreachable")

    monkeypatch.setattr(engine, "docker", docker)
    with pytest.raises(RuntimeError, match="unreachable"):
        await egress.cleanup("orch-test", OWNER)


@pytest.fixture
def network():
    return {
        "Name": "orch-test-net",
        "Id": "b" * 64,
        "Driver": "bridge",
        "Internal": True,
        "EnableIPv6": False,
        "IPAM": {"Config": [{"Subnet": "10.1.2.0/24"}]},
        "Options": {"com.docker.network.bridge.gateway_mode_ipv4": "isolated"},
        "Labels": {"io.orchmesh.egress.owner": OWNER},
        "Containers": {},
    }


@pytest.mark.parametrize("field", ["Internal", "Options", "EnableIPv6", "Containers"])
async def test_never_reuse_a_link_with_extra_connectivity(monkeypatch, network, field):
    network[field] = {
        "Internal": False,
        "Options": {},
        "EnableIPv6": True,
        "Containers": {"other": {"Name": "another-task"}},
    }[field]

    async def docker(*args):
        assert args == ("network", "inspect", "orch-test-net")
        return json.dumps([network])

    monkeypatch.setattr(engine, "docker", docker)
    with pytest.raises(ValueError, match="network"):
        await egress.provision("orch-test", IMAGE, ["pypi.org"], OWNER)


@pytest.fixture
def relay(network, monkeypatch):
    proxy = {
        "Name": "/orch-test-egress",
        "Image": IMAGE,
        "Id": "d" * 64,
        "State": {"Status": "running"},
        "NetworkSettings": {
            "Networks": {
                "bridge": {},
                network["Name"]: {"IPAddress": "10.1.2.1", "NetworkID": network["Id"]},
            }
        },
        "Config": {
            "Labels": {
                "io.orchmesh.egress.owner": OWNER,
                "io.orchmesh.egress.link": network["Id"],
            },
            "Cmd": [
                "python3",
                "-I",
                "/opt/orchmesh/egress.py",
                "10.1.2.0/24",
                json.dumps({"pypi.org": "151.101.64.223"}),
            ],
            "User": "10001:10001",
            "Entrypoint": [],
        },
        "HostConfig": {
            "Runtime": "runsc",
            "NetworkMode": network["Name"],
            "Memory": 128 * 1024**2,
            "MemorySwap": 128 * 1024**2,
            "NanoCpus": 500_000_000,
            "PidsLimit": 32,
            "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
            "ReadonlyRootfs": True,
            "Privileged": False,
            "CapAdd": None,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges"],
            "PortBindings": {},
        },
        "Mounts": [],
    }

    async def docker(what, action, resource):
        assert action == "inspect"
        return json.dumps([network if what == "network" else proxy])

    monkeypatch.setattr(engine, "docker", docker)
    return proxy


async def test_reattach_accepts_docker_empty_mount_options(relay):
    relay["HostConfig"].update(Binds=None, Mounts=[], Tmpfs={}, VolumesFrom=None)
    args = await egress.provision("orch-test", IMAGE, ["pypi.org"], OWNER)
    assert args[-2:] == ["--add-host", "pypi.org:10.1.2.1"]


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "localhost"])
async def test_reattach_requires_pinned_public_destinations(relay, address):
    relay["Config"]["Cmd"][-1] = json.dumps({"pypi.org": address})
    with pytest.raises(ValueError):
        await egress.provision("orch-test", IMAGE, ["pypi.org"], OWNER)


@pytest.mark.parametrize(
    "key,value",
    [
        ("Memory", 0),
        ("MemorySwap", -1),
        ("NanoCpus", 1_000_000_000),
        ("PidsLimit", None),
        ("RestartPolicy", {"Name": "always"}),
        ("Binds", ["/private:/data:ro"]),
        ("Mounts", [{"Type": "volume", "Target": "/data"}]),
        ("Tmpfs", {"/opt": "rw"}),
        ("VolumesFrom", ["db"]),
    ],
)
async def test_reattach_refuses_altered_relay_limits_and_mounts(relay, key, value):
    relay["HostConfig"][key] = value
    with pytest.raises(ValueError, match="relay policy"):
        await egress.provision("orch-test", IMAGE, ["pypi.org"], OWNER)


async def test_reattach_refuses_an_attached_volume(relay):
    relay["Mounts"].append({"Type": "volume", "Destination": "/data"})
    with pytest.raises(ValueError, match="relay policy"):
        await egress.provision("orch-test", IMAGE, ["pypi.org"], OWNER)
