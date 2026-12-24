"""Resolve only HTTP proxy settings for the shared model and search client."""

import urllib.request
from ipaddress import ip_network

import httpx2

from .config import Settings

INVALID_PROXY = "仅支持有效的 HTTP(S) 代理地址。"
INVALID_BYPASS = "代理直连规则无效，请检查 NO_PROXY 或 ORCHMESH_NO_PROXY。"


class _InvalidProxy(httpx2.AsyncBaseTransport):
    """Fail closed on the affected scheme without breaking local endpoints."""

    def __init__(self, message: str = INVALID_PROXY):
        self.message = message

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ProxyError(self.message, request=request)


def _parse(url: str) -> httpx2.Proxy | None:
    try:
        parsed = httpx2.URL(url if "://" in url else "http://" + url)
        if parsed.host and parsed.scheme in {"http", "https"}:
            return httpx2.Proxy(parsed)
    except (httpx2.InvalidURL, ValueError):
        pass
    return None


def _direct(host: str, *, suffix: bool = False) -> str:
    host = host.removesuffix(":*")
    if host == "*" or "://" in host:
        return host
    if host.count(":") > 1 and not host.startswith("["):
        address, separator, prefix = host.partition("/")
        host = f"[{address}]{separator}{prefix}"
    elif host and suffix and not host.startswith(("[", "*")) and "/" not in host:
        host = "*" + host
    return "all://" + host


def _checked(pattern: str) -> str:
    """Validate before HTTPX builds mounts. Never expose a rejected pattern."""
    url = httpx2.URL(pattern)
    if (
        url.scheme not in {"http", "https", "all"}
        or not url.host
        or "*" in url.host[1:]
        or any(c in str(url) for c in "@%?#")
        or (url.port is not None and not 0 < url.port <= 65535)
    ):
        raise ValueError
    if url.path != "/":
        if url.port or not url.path[1:].isdigit():
            raise ValueError
        ip_network(url.host + url.path, strict=False)
    return str(url)


def _routes(settings: Settings) -> tuple[dict[str, httpx2.Proxy | None], set[str], str]:
    custom = map(str.strip, settings.no_proxy.split(","))
    bypass = {_direct(host) for host in custom if host}
    if explicit := settings.http_proxy.get_secret_value():
        source = "ORCHMESH_HTTP_PROXY"
        routes = {"all": _parse(explicit)}
    else:
        system = urllib.request.getproxies_environment()
        source = "环境变量"
        if not system.keys() & {"http", "https", "all"}:
            # urllib.getproxies() alone skips macOS settings even for NO_PROXY.
            read_system = getattr(
                urllib.request, "getproxies_macosx_sysconf", urllib.request.getproxies
            )
            system = (read_system() or {}) | system
            source = "系统代理"
        standard = map(str.strip, system.get("no", "").split(","))
        bypass.update(_direct(host, suffix=True) for host in standard if host)
        routes = {
            scheme: _parse(url)
            for scheme in ("http", "https")
            if (url := system.get(scheme) or system.get("all"))
        }
    if not routes or "*" in bypass:
        return {}, set(), "直连"
    try:
        return routes, {_checked(pattern) for pattern in bypass}, source
    except (httpx2.InvalidURL, ValueError):
        raise ValueError(INVALID_BYPASS) from None


def proxy_source(settings: Settings) -> str:
    routes, _, source = _routes(settings)
    if None in routes.values():
        raise ValueError(INVALID_PROXY)
    return source


def proxy_mounts(settings: Settings) -> dict[str, httpx2.AsyncBaseTransport | None]:
    # Local model servers must stay direct even with a custom bypass list.
    mounts: dict[str, httpx2.AsyncBaseTransport | None] = dict.fromkeys(
        _direct(host)
        for host in (
            "*localhost",
            "*localhost.",
            "127.0.0.0/8",
            "::1/128",
            "::ffff:7f00:0/104",
        )
    )
    try:
        routes, bypass, _ = _routes(settings)
    except ValueError:
        mounts["all://"] = _InvalidProxy(INVALID_BYPASS)
        return mounts
    mounts.update(dict.fromkeys(bypass))
    for scheme, proxy in routes.items():
        mounts[scheme + "://"] = (
            httpx2.AsyncHTTPTransport(proxy=proxy, trust_env=False)
            if proxy
            else _InvalidProxy()
        )
    return mounts
