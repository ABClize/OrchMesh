"""No transport can forward connection headers across origins or onto private hosts."""

import httpx2
import pytest
from pydantic import ValidationError

from orchmesh.config import Settings
from orchmesh.platform import outbound


@pytest.mark.parametrize(
    "value",
    [
        "http://dns.example/query",
        "https://a:b@example.com",
        "https://resolver.example/#bad",
    ],
)
def test_only_an_explicit_https_resolver_is_accepted(value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, public_dns_url=value)


@pytest.mark.parametrize(
    "address",
    [
        "198.18.1.2",
        "127.0.0.1",
        "169.254.169.254",
        "10.1.2.1",
        "168.63.129.16",
        "224.1.2.3",
        "0.0.0.0",
        "192.168.0.1",
        "100.64.1.2",
        "::ffff:127.0.0.1",
    ],
)
async def test_no_private_or_platform_targets(address):
    with pytest.raises(ValueError):
        await outbound.resolve(Settings(_env_file=None), address)


async def test_public_answer_is_used_directly_with_tls_name_and_no_re_resolution(
    monkeypatch,
):
    settings = Settings(
        _env_file=None, public_dns_url="https://resolver.example/resolve"
    )
    calls = []

    async def lookup(settings, host):
        assert host == "example.com"
        calls.append(host)
        return ["93.184.216.34"]

    async def send(self, req):
        assert req.extensions["sni_hostname"] == "example.com"
        assert req.headers["Host"] == "example.com"
        assert str(req.url) == "https://93.184.216.34/mcp"
        assert req.headers["authorization"] == "private"
        return httpx2.Response(204)

    monkeypatch.setattr(outbound, "lookup", lookup)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    url = "https://example.com/mcp"
    async with httpx2.AsyncClient(
        transport=outbound.Destination(settings, url)
    ) as client:
        with pytest.raises(ValueError):
            await client.get(
                "https://another.example/mcp", headers={"authorization": "private"}
            )
        assert (
            await client.get(url, headers={"authorization": "private"})
        ).status_code == 204
    assert calls == ["example.com"]


async def test_mixed_dns_answers_are_not_eligible(monkeypatch):
    async def lookup(settings, host):
        return ["8.8.8.8", "127.0.0.1"]

    monkeypatch.setattr(outbound, "lookup", lookup)
    with pytest.raises(ValueError):
        await outbound.resolve(Settings(_env_file=None), "example.com")
