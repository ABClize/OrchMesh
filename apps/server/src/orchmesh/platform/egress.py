"""One isolated link per task, with a trusted, separately owned HTTPS relay."""

import ipaddress
import json

from ..config import Settings
from . import engine, outbound

_OWNER = "io.orchmesh.egress.owner"
_LINK = "io.orchmesh.egress.link"
_GATEWAY = "com.docker.network.bridge.gateway_mode_ipv4"
_COMMAND = ["python3", "-I", "/opt/orchmesh/egress.py"]
_MEMORY_MIB = 128
_CPUS = 0.5
_PIDS = 32


def network_name(name: str) -> str:
    return name + "-net"


async def _lookup(kind: str, key: str, owner: str) -> dict | None:
    try:
        (info,) = json.loads(await engine.docker(kind, "inspect", key))
    except engine.Missing:
        return None
    metadata = info["Config"] if kind == "container" else info
    labels = metadata.get("Labels") or {}
    if labels.get(_OWNER) != owner or info["Name"].removeprefix("/") != key:
        raise ValueError("Refusing to manage unrelated egress resource")
    return info


async def _link(name: str, owner: str) -> dict:
    link = network_name(name)
    network = await _lookup("network", link, owner)
    if not network:
        await engine.docker(
            "network",
            "create",
            "--internal",
            "--driver",
            "bridge",
            "--opt",
            f"{_GATEWAY}=isolated",
            "--label",
            f"{_OWNER}={owner}",
            link,
        )
        network = await _lookup("network", link, owner)
    if (
        not network
        or network["Driver"] != "bridge"
        or not network["Internal"]
        or network["EnableIPv6"]
        or network["Options"].get(_GATEWAY) != "isolated"
        or any(item.get("Gateway") for item in network["IPAM"]["Config"])
        or any(
            endpoint["Name"] not in (name, name + "-egress")
            for endpoint in network["Containers"].values()
        )
    ):
        raise ValueError("Unexpected task network")
    return network


async def _verify(
    proxy: dict, network: dict, image: str, hosts: list[str], settings: Settings
) -> None:
    config = proxy["Config"]
    policy = proxy["HostConfig"]
    args = config["Cmd"]
    routes = json.loads(args[-1])
    if (
        config["Labels"].get(_LINK) != network["Id"]
        or proxy["Image"] != image
        or args[:-1] != [*_COMMAND, network["IPAM"]["Config"][0]["Subnet"]]
        or not isinstance(routes, dict)
        or sorted(routes) != sorted(hosts)
        or config["User"] != "10001:10001"
        or config["Entrypoint"]
        or policy["Runtime"] != "runsc"
        or policy["NetworkMode"] != network["Name"]
        or policy.get("Memory") != _MEMORY_MIB * 1024**2
        or policy.get("MemorySwap") != _MEMORY_MIB * 1024**2
        or policy.get("NanoCpus") != int(_CPUS * 1_000_000_000)
        or policy.get("PidsLimit") != _PIDS
        or (policy.get("RestartPolicy") or {}).get("Name") != "no"
        or not policy["ReadonlyRootfs"]
        or policy["Privileged"]
        or policy["CapAdd"]
        or policy["CapDrop"] != ["ALL"]
        or policy["SecurityOpt"] != ["no-new-privileges"]
        or policy["PortBindings"]
        # Before start, HostConfig can declare mounts not yet in Mounts.
        or any(policy.get(k) for k in ("Binds", "Mounts", "Tmpfs", "VolumesFrom"))
        or config.get("Volumes")
        or proxy["Mounts"]
    ):
        raise ValueError("Unexpected egress relay policy")
    for ip in routes.values():
        # Reject hostnames before invoking the shared public-address checks.
        # A takeover must never re-resolve a previously pinned route.
        if str(ipaddress.IPv4Address(ip)) != ip:
            raise ValueError("Expected a pinned IPv4 address")
        await outbound.resolve(settings, ip)


async def provision(
    name: str,
    image: str,
    hosts: list[str],
    owner: str,
    *,
    settings: Settings | None = None,
) -> list[str]:
    """Return arguments for a task with no route or DNS to the outside world."""
    settings = settings or Settings()
    network = await _link(name, owner)
    (route,) = network["IPAM"]["Config"]
    subnet = route["Subnet"]
    link, relay = network["Name"], name + "-egress"
    proxy = await _lookup("container", relay, owner)
    if not proxy:
        # Pin validated public IPv4 addresses once. The task can never supply
        # an upstream address, port or resolver, including on worker takeover.
        routes = {host: await outbound.resolve(settings, host) for host in hosts}
        await engine.docker(
            "create",
            "--pull",
            "never",
            "--name",
            relay,
            "--label",
            f"{_OWNER}={owner}",
            "--label",
            f"{_LINK}={network['Id']}",
            "--network",
            link,
            "--runtime",
            "runsc",
            "--read-only",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--log-driver",
            "none",
            "--memory",
            f"{_MEMORY_MIB}m",
            "--memory-swap",
            f"{_MEMORY_MIB}m",
            "--cpus",
            str(_CPUS),
            "--pids-limit",
            str(_PIDS),
            image,
            *_COMMAND,
            subnet,
            json.dumps(routes, sort_keys=True),
        )
        proxy = await _lookup("container", relay, owner)
    if not proxy:
        raise ValueError("Egress relay missing")
    await _verify(proxy, network, image, hosts, settings)
    cid = proxy["Id"]
    if proxy["State"]["Status"] == "created":
        if set(proxy["NetworkSettings"]["Networks"]) == {link}:
            await engine.docker("network", "connect", "bridge", cid)
        await engine.docker("start", cid)
        proxy = await _lookup("container", relay, owner)
    if (
        not proxy
        or proxy["Id"] != cid
        or proxy["State"]["Status"] != "running"
        or set(proxy["NetworkSettings"]["Networks"]) != {link, "bridge"}
    ):
        raise ValueError("Egress relay unavailable")
    endpoint = proxy["NetworkSettings"]["Networks"][link]
    address = ipaddress.IPv4Address(endpoint["IPAddress"])
    if endpoint["NetworkID"] != network["Id"] or address not in ipaddress.IPv4Network(
        subnet
    ):
        raise ValueError("Egress network changed")
    # Internal bridges have no default gateway. Do not forward DNS to a
    # public resolver, even for arbitrary queries outside the allowlist.
    args = [
        "--network",
        link,
        "--dns",
        "127.0.0.1",
        "--dns-option",
        "attempts:1",
        "--dns-option",
        "timeout:1",
    ]
    for host in hosts:
        args.extend(["--add-host", f"{host}:{address}"])
    return args


async def cleanup(name: str, owner: str) -> None:
    link, relay = network_name(name), name + "-egress"
    network = await _lookup("network", link, owner)
    proxy = await _lookup("container", relay, owner)
    if proxy:
        await engine.docker("rm", "--force", proxy["Id"])
    if network:
        await engine.docker("network", "rm", network["Id"])
    if await _lookup("container", relay, owner) or await _lookup(
        "network", link, owner
    ):
        raise ValueError("Egress resources still registered")
