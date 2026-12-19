"""Validate the origin and pin each request to a public address."""

import asyncio
import ipaddress
import socket

import httpx2

from ..config import Settings


async def lookup(settings: Settings, host: str) -> list[str]:
    if not settings.public_dns_url:
        rows = await asyncio.get_running_loop().getaddrinfo(
            host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
        )
        return [str(row[4][0]) for row in rows]
    # Use a separate HTTP client. Application cookies, MCP and model headers never
    # go to DNS. The admin-supplied resolver accepts the DNS JSON A-query format.
    async with httpx2.AsyncClient(
        timeout=6,
        trust_env=False,
        proxy=settings.http_proxy.get_secret_value() or None,
        follow_redirects=False,
    ) as resolver:
        reply = await resolver.get(
            settings.public_dns_url,
            params={"name": host, "type": "A"},
            headers={"Accept": "application/dns-json"},
        )
        reply.raise_for_status()
        value = reply.json()
        if value.get("Status") != 0:
            raise ValueError("Unable to resolve hostname")
        return [r["data"] for r in value.get("Answer", []) if r.get("type") == 1]


async def resolve(settings: Settings, host: str) -> str:
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.rstrip(".").lower().endswith(
            (".local", ".localhost", ".internal")
        ):
            raise ValueError("Not a public DNS name") from None
        async with asyncio.timeout(8):
            answers = await lookup(settings, host)
    else:
        answers = [str(literal)]
    # Dial IPv4 only. Never fall back to resolving the original name after validation.
    for address in answers:
        ip = ipaddress.IPv4Address(address)
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or str(ip) == "168.63.129.16"
        ):
            raise ValueError("Non-public address")
    if not answers:
        raise ValueError("No public address")
    return answers[0]


def origin(url: httpx2.URL) -> str:
    return f"{url.scheme}://{url.netloc.decode('ascii')}"


class Destination(httpx2.AsyncHTTPTransport):
    """Credentials stay on one origin, including SSE's separate POST channel."""

    def __init__(self, settings: Settings, endpoint: str, *, mcp: bool = False):
        self.endpoint = httpx2.URL(endpoint)
        self.settings = settings
        if (
            self.endpoint.scheme not in {"http", "https"}
            or not self.endpoint.host
            or self.endpoint.userinfo
        ):
            raise ValueError("Invalid HTTP origin")
        self.trusted = mcp and origin(self.endpoint) in settings.mcp_trusted_origins
        super().__init__(
            trust_env=False,
            proxy=None
            if self.trusted
            else settings.http_proxy.get_secret_value() or None,
        )

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if origin(request.url) != origin(self.endpoint) or request.url.userinfo:
            raise ValueError("Unexpected request origin")
        if self.trusted:
            return await super().handle_async_request(request)
        host = request.url.raw_host.decode("ascii")
        ip = await resolve(self.settings, host)
        headers = httpx2.Headers(request.headers)
        headers["Host"] = request.url.netloc.decode("ascii")
        pinned = httpx2.Request(
            request.method,
            request.url.copy_with(host=ip),
            headers=headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await super().handle_async_request(pinned)
