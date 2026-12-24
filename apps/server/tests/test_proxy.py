"""Exercise the shared model/search client without leaving the loopback interface."""

import asyncio
import os
import socket
import urllib.request

import httpx2
import pytest

from orchmesh.config import Settings
from orchmesh.models import http_client
from orchmesh.proxy import proxy_source


@pytest.fixture
async def endpoint(monkeypatch):
    for name in os.environ:
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)

    # Resolve test domains locally, including when a proxy should have been used.
    resolve = socket.getaddrinfo
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *args, **kw: resolve("127.0.0.1", *args, **kw),
    )

    async def handle(reader, writer):
        request = await reader.readuntil(b"\r\n\r\n")
        target = request.split(b" ", 2)[1]
        writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + target)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async with await asyncio.start_server(handle, "127.0.0.1", 0) as server:
        yield server.sockets[0].getsockname()[1]


async def test_model_client_honors_environment_and_keeps_loopback_direct(
    monkeypatch, endpoint
):
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{endpoint}")
    monkeypatch.setenv("NO_PROXY", "internal.invalid,*.local:*,localhost")
    settings = Settings(_env_file=None, no_proxy="")
    async with http_client(settings) as client:
        # Forward proxies receive absolute URIs. Direct servers receive paths.
        remote = f"http://model.invalid:{endpoint}/v1"
        assert (await client.get(remote)).text == remote
        for host in (
            "127.0.0.1",
            "localhost",
            "[::ffff:127.0.0.1]",
            "api.internal.invalid",
            "model.local",
        ):
            assert (await client.get(f"http://{host}:{endpoint}/v1")).text == "/v1"


async def test_project_proxy_precedes_system_without_disclosing_credentials(
    endpoint, monkeypatch
):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    assert proxy_source(Settings(_env_file=None)) == "环境变量"
    settings = Settings(
        _env_file=None,
        http_proxy=f"http://user:example@127.0.0.1:{endpoint}",
        no_proxy="direct.invalid",
    )
    assert proxy_source(settings) == "ORCHMESH_HTTP_PROXY"
    async with http_client(settings) as client:
        remote = f"http://model.invalid:{endpoint}/v1"
        assert (await client.get(remote)).text == remote
        direct = f"http://direct.invalid:{endpoint}/v1"
        assert (await client.get(direct)).text == "/v1"
        # Existing project exclusions match exact hosts unless a wildcard was set.
        other = f"http://other.direct.invalid:{endpoint}/v1"
        assert (await client.get(other)).text == other


async def test_unsupported_fallback_does_not_override_scheme_proxies(
    endpoint, monkeypatch
):
    settings = Settings(_env_file=None)
    monkeypatch.setenv("ALL_PROXY", "socks5://person:private@127.0.0.1:1")
    with pytest.raises(ValueError, match=r"^仅支持有效的 HTTP\(S\) 代理地址。$"):
        proxy_source(settings)
    for scheme in ("HTTP", "HTTPS"):
        monkeypatch.setenv(f"{scheme}_PROXY", f"http://127.0.0.1:{endpoint}")
    assert proxy_source(settings) == "环境变量"
    async with http_client(settings) as client:
        remote = f"http://model.invalid:{endpoint}/v1"
        assert (await client.get(remote)).text == remote


@pytest.mark.parametrize(
    "rule", ["192.0.2.0/33", "internal.invalid:private", "internal.*"]
)
async def test_invalid_bypass_blocks_proxy_without_breaking_startup_or_local_models(
    endpoint, monkeypatch, rule
):
    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{endpoint}")
    monkeypatch.setenv("NO_PROXY", rule)
    settings = Settings(_env_file=None)
    message = "^代理直连规则无效，请检查 NO_PROXY 或 ORCHMESH_NO_PROXY。$"
    async with http_client(settings) as client:
        assert (await client.get(f"http://127.0.0.1:{endpoint}/v1")).text == "/v1"
        with pytest.raises(httpx2.ProxyError, match=message):
            await client.get(f"http://internal.invalid:{endpoint}/v1")
    with pytest.raises(ValueError, match=message):
        proxy_source(settings)


async def test_no_proxy_alone_adds_exclusions_to_macos_system_proxy(
    endpoint, monkeypatch
):
    monkeypatch.setenv("NO_PROXY", "direct.invalid")
    monkeypatch.setattr(
        urllib.request,
        "getproxies_macosx_sysconf",
        lambda: {"http": f"http://127.0.0.1:{endpoint}"},
        raising=False,
    )
    settings = Settings(_env_file=None)
    assert proxy_source(settings) == "系统代理"
    async with http_client(settings) as client:
        remote = f"http://model.invalid:{endpoint}/v1"
        assert (await client.get(remote)).text == remote
        direct = f"http://direct.invalid:{endpoint}/v1"
        assert (await client.get(direct)).text == "/v1"
