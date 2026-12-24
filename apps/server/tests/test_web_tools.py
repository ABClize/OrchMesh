"""Web tools stay on the platform. No VM or model credentials are used here."""

import json
from contextlib import aclosing
from unittest.mock import AsyncMock

import httpx2
import pytest
from conftest import authenticated
from pydantic import SecretStr
from scenarios import admit, configure, start
from test_task_coordination import series
from toolkit import invoke, toolset

from orchmesh.platform import web_tools
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.platform.turn import prepare
from orchmesh.storage import Task


async def test_web_grants_are_frozen_and_do_not_follow_siblings(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        service.settings.search_api_key = SecretStr("new-key")
        async with service.db.sessions() as session:
            parent = await prepare(session, await session.get(Task, root.task_id), root)
            sub = await prepare(session, await session.get(Task, child.task_id), child)
        web = {"web_fetch", "web_search"}
        assert web & toolset(parent).tools.keys() == {"web_fetch"}
        assert not web & toolset(sub).tools.keys()
        for token, name, arguments in [
            (root, "web_search", {"query": "weather"}),
            (child, "web_fetch", {"url": "https://example.com"}),
        ]:
            with pytest.raises(PlatformToolError, match="WEB_UNAVAILABLE"):
                await invoke(service, token, name, arguments)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "http://127.0.0.1:1/",
        "http://[::1]:1/",
        "https://alice:credential@example.com",
        "http://169.254.169.254/",
    ],
)
async def test_official_fetch_blocks_local_and_authenticated_urls(url):
    with pytest.raises(PlatformToolError, match="FETCH_FAILED") as exc:
        await web_tools.fetch(url)
    assert url not in str(exc.value) and "credential" not in str(exc.value)


async def test_fetch_converts_html_limits_bytes_and_skips_scripts(monkeypatch):
    from pydantic_ai.common_tools import web_fetch

    url = "https://example.com/page"
    response = httpx2.Response(
        200,
        headers={"Content-Type": "text/html"},
        text="<html><title>Result</title><body><h1>Market</h1><script>secret</script></body></html>",
        request=httpx2.Request("GET", url),
    )
    download = AsyncMock(return_value=response)
    monkeypatch.setattr(web_fetch, "safe_download", download)
    result = await web_tools.fetch(url)
    assert "Market" in result["content"] and "secret" not in result["content"]
    assert not download.await_args.kwargs["allow_local"]
    assert download.await_args.kwargs["max_bytes"] <= 4 * 1024**2


async def test_search_uses_only_its_dedicated_client_and_reports_real_sources(app):
    service = configure(app)
    service.settings.search_api_key = SecretStr("search-only")
    service.settings.search_base_url = "https://search.invalid/anthropic/v1"
    service.settings.search_model = "deepseek-v4-flash"

    def respond(req):
        assert str(req.url) == "https://search.invalid/anthropic/v1/messages"
        assert req.headers["x-api-key"] == "search-only"
        data = json.loads(req.content)
        assert data["tools"] == [
            {"name": "web_search", "type": "web_search_20250305", "max_uses": 1}
        ]
        assert "market" in str(data["messages"])
        item = {
            "type": "web_search_result",
            "url": "https://example.com",
            "title": "Paper",
            "encrypted_content": "private",
            "page_age": None,
            "snippet": "public",
        }
        return httpx2.Response(
            200,
            json={
                "id": "msg",
                "model": "deepseek-v4-flash",
                "type": "message",
                "role": "assistant",
                "content": [
                    {
                        "type": "web_search_tool_result",
                        "tool_use_id": "call",
                        "content": [item, item],
                    },
                    {"type": "text", "text": "unverified summary"},
                ],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 42, "output_tokens": 40},
            },
        )

    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http,
        aclosing(await authenticated(app)) as client,
    ):
        service.http = http
        _, _, tid = await admit(service, client)
        token = await start(service, tid)
        async with service.db.sessions() as session:
            turn = await prepare(session, await session.get(Task, tid), token)
        assert "web_search" in toolset(turn).tools
        assert "search-only" not in str(turn)
        reply = await invoke(service, token, "web_search", {"query": "market"})
        assert reply["results"] == [
            {"url": "https://example.com", "title": "Paper", "snippet": "public"}
        ]
        service.settings.search_api_key = SecretStr("")
        with pytest.raises(PlatformToolError, match="WEB_UNAVAILABLE"):
            await invoke(service, token, "web_search", {"query": "new"})


async def test_bailian_search_returns_only_provider_sources_and_freezes_protocol(app):
    service = configure(app)
    settings = service.settings
    settings.search_api = "dashscope"
    settings.search_api_key = SecretStr("search-only")
    settings.search_base_url = "https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1"
    settings.search_model = "qwen4-max"
    source = {"title": "Example", "url": "https://example.org/doc", "index": 1}
    seen = []

    def respond(req):
        assert str(req.url) == (
            "https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1/"
            "services/aigc/multimodal-generation/generation"
        )
        assert req.headers["authorization"] == "Bearer search-only"
        data = json.loads(req.content)
        assert data["model"] == "qwen4-max"
        assert data["parameters"]["enable_search"]
        options = data["parameters"]["search_options"]
        assert options["forced_search"] and options["enable_source"]
        assert "SDK" in str(data["input"]["messages"])
        seen.append(True)
        items = [source, source, {"url": "file:///etc/hosts"}] if len(seen) == 1 else []
        return httpx2.Response(
            200,
            json={
                "output": {
                    "choices": [
                        {"message": {"content": [{"text": "https://invented.invalid"}]}}
                    ],
                    "search_info": {"search_results": items},
                }
            },
        )

    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as http,
        aclosing(await authenticated(app)) as client,
    ):
        service.http = http
        _, _, tid = await admit(service, client)
        token = await start(service, tid)
        result = await invoke(service, token, "web_search", {"query": "SDK"})
        assert result["results"] == [
            {"title": "Example", "url": "https://example.org/doc", "snippet": ""}
        ]
        with pytest.raises(PlatformToolError, match="SEARCH_FAILED"):
            await invoke(
                service, token, "web_search", {"query": "SDK again"}, key="two"
            )
        settings.search_api = "anthropic-messages"
        with pytest.raises(PlatformToolError, match="WEB_UNAVAILABLE"):
            await invoke(service, token, "web_search", {"query": "SDK"}, key="three")
        assert len(seen) == 2


async def test_optional_public_dns_validates_each_redirect_and_never_forwards_headers(
    monkeypatch,
):
    from orchmesh.config import Settings
    from orchmesh.platform import outbound

    settings = Settings(
        _env_file=None, public_dns_url="https://resolver.example/resolve"
    )

    async def lookup(settings, host):
        assert host == "example.com"
        return ["93.184.216.34"]

    requests = []

    async def serve(self, req):
        assert "Cookie" not in req.headers
        requests.append(str(req.url))
        return httpx2.Response(
            302,
            headers={"location": "https://127.0.0.1/", "Set-Cookie": "value=private"},
        )

    monkeypatch.setattr(outbound, "lookup", lookup)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", serve)
    with pytest.raises(PlatformToolError, match="FETCH_FAILED"):
        await web_tools.fetch("https://example.com/link", settings)
    assert requests == ["https://93.184.216.34/link"]


def test_search_key_alone_never_picks_a_vendor_or_incomplete_route(tmp_path):
    from orchmesh.config import Settings

    settings = Settings(_env_file=None, data_dir=tmp_path, search_api_key="isolated")
    assert web_tools.search_route(settings) is None
    settings.search_base_url = "https://example.org"
    assert web_tools.search_route(settings) is None
    settings.search_model = "test"
    assert web_tools.search_route(settings) == {
        "endpoint": "https://example.org",
        "model": "test",
    }
    settings.search_api = "dashscope"
    assert web_tools.search_route(settings) is None
