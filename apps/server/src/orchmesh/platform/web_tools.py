"""Platform-controlled public retrieval. Never install search credentials in a guest."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, cast
from urllib.parse import urljoin, urlsplit

import httpx2
from anthropic import AsyncAnthropic
from bs4 import BeautifulSoup
from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.common_tools.web_fetch import web_fetch_tool
from pydantic_ai.messages import BinaryContent
from pydantic_ai.toolsets import FunctionToolset

from ..config import Settings
from ..search_settings import load_search
from .dependencies import RunDeps
from .outbound import Destination
from .tool_errors import PlatformToolError

FETCH = web_fetch_tool(
    max_download_bytes=4 * 1024**2,
    max_content_length=32000,
    timeout=20,
    allow_local_urls=False,
)


def search_route(settings: Settings) -> dict | None:
    return load_search(settings).route()


def register(group: FunctionToolset[RunDeps], *, search: bool) -> None:
    group.add_function(web_fetch)
    if search:
        group.add_function(web_search)


def valid_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        return bool(
            len(url) <= 4096
            and parsed.scheme in {"http", "https"}
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def readable(data: bytes, typ: str, location: str) -> dict:
    title = ""
    if typ in ("text/html", "application/xhtml+xml"):
        doc = BeautifulSoup(data, "html.parser")
        title = doc.title.get_text(strip=True)[:500] if doc.title else ""
        content = doc.get_text(" ", strip=True)
    elif typ.startswith("text/") or typ == "application/json":
        content = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Text resources only")
    return {"url": location, "title": title, "content": content[:32000]}


async def resolved_fetch(url: str, settings: Settings):
    """An explicit public DNS resolver was configured for synthetic local DNS."""
    for _ in range(6):
        if not valid_url(url):
            raise ValueError("Invalid redirect")
        async with (
            httpx2.AsyncClient(
                transport=Destination(settings, url),
                trust_env=False,
                timeout=15,
                follow_redirects=False,
                headers={"Accept-Encoding": "identity"},
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.has_redirect_location:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            if (
                response.headers.get("content-encoding", "identity").lower()
                != "identity"
            ):
                raise ValueError("Unexpected encoding")
            data = bytearray()
            async for block in response.aiter_raw():
                if len(data) + len(block) > 2 * 1024**2:
                    raise ValueError("Page too large")
                data.extend(block)
            typ = response.headers.get("content-type", "").split(";")[0].strip().lower()
            return await asyncio.to_thread(readable, bytes(data), typ, url)
    raise ValueError("Too many redirects")


async def fetch(url: str, settings: Settings | None = None):
    try:
        if not valid_url(url):
            raise ValueError
        async with asyncio.timeout(25):
            if settings and settings.public_dns_url:
                return await resolved_fetch(url, settings)
            download = cast(Callable[[str], Awaitable[Any]], FETCH.function)
            data = await download(url)
        if isinstance(data, BinaryContent):
            raise ValueError("Text resources only")
        return data
    except Exception:
        raise PlatformToolError(
            "FETCH_FAILED", "无法读取此公开网页。请检查地址及内容类型。"
        ) from None


async def dashscope_sources(client, route: dict, query: str, key: str) -> list[dict]:
    endpoint = route["endpoint"]
    response = await client.post(
        endpoint + "/services/aigc/multimodal-generation/generation",
        headers={"Authorization": "Bearer " + key},
        json={
            "model": route["model"],
            "input": {"messages": [{"role": "user", "content": [{"text": query}]}]},
            "parameters": {
                "max_tokens": 1536,
                "enable_search": True,
                "search_options": {
                    "search_strategy": "turbo",
                    "forced_search": True,
                    "enable_source": True,
                },
            },
        },
        follow_redirects=False,
    )
    response.raise_for_status()
    return response.json()["output"]["search_info"]["search_results"]


async def search(service, query: str, route: dict, key: str):
    try:
        if route.get("api") == "dashscope":
            async with asyncio.timeout(40):
                items = await dashscope_sources(service.http, route, query, key)
            return public_results(items, {})
        client = AsyncAnthropic(
            api_key=key,
            default_headers={"x-api-key": key},
            base_url=route["endpoint"].removesuffix("/v1"),
            http_client=service.http,
            max_retries=0,
        )
        async with asyncio.timeout(40):
            message = await client.messages.create(
                model=route["model"],
                max_tokens=2048,
                thinking={"type": "disabled"},
                messages=[{"role": "user", "content": "Search the web for: " + query}],
                tools=[
                    {"name": "web_search", "type": "web_search_20250305", "max_uses": 1}
                ],
            )
        # Only return provider-reported sources, never a generated list of URLs.
        blocks = message.model_dump().get("content", [])
        excerpts = {
            c["url"]: c.get("cited_text", "")
            for block in blocks
            for c in (block.get("citations") or [])
            if c.get("url")
        }
        items = [
            item
            for block in blocks
            if block.get("type") == "web_search_tool_result"
            and isinstance(block.get("content"), list)
            for item in block["content"]
            if item.get("type") == "web_search_result"
        ]
        return public_results(items, excerpts)
    except Exception:
        raise PlatformToolError("SEARCH_FAILED", "未取得可核对的搜索来源。") from None


def public_results(items: list[dict], excerpts: dict) -> dict:
    results = {}
    for item in items:
        url = item.get("url") or ""
        if valid_url(url):
            results[url] = {
                "url": url,
                "title": (item.get("title") or url)[:500],
                "snippet": (item.get("snippet") or excerpts.get(url) or "")[:1500],
            }
    if not results:
        raise ValueError("No verified sources")
    return {"results": list(results.values())[:10]}


async def _authorized_route(ctx: RunContext[RunDeps]) -> dict | None:
    from .coordination import authorized

    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        if "web" not in task.definition.get("tools", []):
            raise PlatformToolError("WEB_UNAVAILABLE", "本任务无法使用该网络工具。")
        return task.inputs.execution_spec.get("search")


async def web_fetch(
    ctx: RunContext[RunDeps], url: Annotated[str, Field(min_length=1, max_length=4096)]
):
    """Read a public page as untrusted text."""
    await _authorized_route(ctx)
    return await fetch(url, ctx.deps.app.settings)


async def web_search(
    ctx: RunContext[RunDeps],
    query: Annotated[str, Field(min_length=1, max_length=1000)],
):
    """Search public sources. No private data."""
    route = await _authorized_route(ctx)
    config = load_search(ctx.deps.app.settings)
    if not route or route != config.route():
        raise PlatformToolError("WEB_UNAVAILABLE", "本任务无法使用该网络工具。")
    return await search(ctx.deps.app, query, route, config.api_key.get_secret_value())
