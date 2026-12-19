"""Platform-controlled public retrieval. Never install search credentials in a VM."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urljoin, urlsplit

import httpx2
from anthropic import AsyncAnthropic
from bs4 import BeautifulSoup
from pydantic_ai.common_tools.web_fetch import web_fetch_tool
from pydantic_ai.messages import BinaryContent

from ..config import Settings
from .outbound import Destination
from .tool_errors import PlatformToolError

if TYPE_CHECKING:
    from .coordination import Claim

FETCH = web_fetch_tool(
    max_download_bytes=4 * 1024**2,
    max_content_length=32000,
    timeout=20,
    allow_local_urls=False,
)


def search_route(settings: Settings) -> dict | None:
    if not settings.search_api_key.get_secret_value():
        return None
    return {
        "endpoint": settings.search_base_url.rstrip("/"),
        "model": settings.search_model,
    }


def catalog(search: bool) -> list[dict]:
    result = [
        {
            "name": "web_fetch",
            "description": "Read a public page as untrusted text.",
            "schema": FETCH.tool_def.parameters_json_schema,
            "web": True,
        }
    ]
    if search:
        result.append(
            {
                "name": "web_search",
                "description": "Search public sources. No private data.",
                "schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 1000}
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                "web": True,
            }
        )
    return result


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


async def search(service, query: str, route: dict):
    try:
        key = service.settings.search_api_key.get_secret_value()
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
        results = {}
        for block in blocks:
            if block.get("type") != "web_search_tool_result" or not isinstance(
                block.get("content"), list
            ):
                continue
            for item in block["content"]:
                url = item.get("url") or ""
                if item.get("type") == "web_search_result" and valid_url(url):
                    results[url] = {
                        "url": url,
                        "title": (item.get("title") or url)[:500],
                        "snippet": (item.get("snippet") or excerpts.get(url) or "")[
                            :1500
                        ],
                    }
        if not results:
            raise ValueError("No verified sources")
        return {"results": list(results.values())[:10]}
    except Exception:
        raise PlatformToolError("SEARCH_FAILED", "未取得可核对的搜索来源。") from None


async def invoke(service, token: "Claim", name: str, args: dict):
    from .coordination import authorized

    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        permitted = "web" in task.definition.get("tools", [])
        route = task.inputs.execution_spec.get("search")
    if permitted and name == "web_fetch":
        return await fetch(args["url"], service.settings)
    if (
        permitted
        and name == "web_search"
        and route
        and route == search_route(service.settings)
    ):
        return await search(service, args["query"], route)
    raise PlatformToolError("WEB_UNAVAILABLE", "本任务无法使用该网络工具。")
