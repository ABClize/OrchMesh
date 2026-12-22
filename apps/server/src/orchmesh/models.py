"""Resolve provider settings and credentials at the Pydantic AI boundary."""

from urllib.parse import urlsplit

from .config import ModelProfile, Settings


def validate_model(settings: Settings) -> None:
    profiles = settings.model_profiles()
    if not profiles:
        if settings.model_base_url or settings.model_api_key.get_secret_value():
            raise ValueError("Model requires BASE_URL, API_KEY and ID together")
        return
    if len({p.key for p in profiles}) != len(profiles):
        raise ValueError("Model keys must be unique")
    settings.resolve_model()
    for profile in profiles:
        url = urlsplit(profile.base_url)
        if url.scheme not in ("http", "https") or not url.hostname or url.username:
            raise ValueError("Model BASE_URL must be an HTTP(S) endpoint")
        if not profile.api_key.get_secret_value():
            raise ValueError("Model API_KEY is required")
        if set(profile.reasoning_efforts or {}) - {
            "off",
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        }:
            raise ValueError("Unsupported reasoning effort")


def is_deepseek(profile: ModelProfile) -> bool:
    return bool(
        profile.thinking_format == "deepseek"
        or urlsplit(profile.base_url).hostname == "api.deepseek.com"
    )


def http_client(settings: Settings):
    import httpx2

    proxy = settings.http_proxy.get_secret_value() or None
    direct: dict[str, None] = {}
    for value in settings.no_proxy.split(",") if proxy else ():
        host = value.strip()
        if host == "*":
            proxy = None
            break
        if not host:
            continue
        if host.count(":") > 1 and not host.startswith("["):
            host = "[" + host + "]"
        direct[host if "://" in host else "all://" + host] = None
    return httpx2.AsyncClient(
        proxy=proxy,
        mounts=direct,
        timeout=180,
        trust_env=False,
        follow_redirects=False,
    )


def resolve_provider(client, profile: ModelProfile, reasoning: str = "default"):
    """Build the provider locally. Credentials never go into step inputs."""
    from pydantic import TypeAdapter
    from pydantic_ai.models.openai import (
        OpenAIChatModel,
        OpenAIResponsesModel,
        OpenAIResponsesModelSettings,
    )
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.settings import ThinkingEffort

    route = {
        "base_url": profile.base_url,
        "api_key": profile.api_key.get_secret_value(),
        "http_client": client,
    }
    options: OpenAIResponsesModelSettings = {}
    if profile.max_output_tokens:
        options["max_tokens"] = profile.max_output_tokens
    selected = (profile.reasoning_efforts or {}).get(reasoning, reasoning)
    effort = (
        TypeAdapter(ThinkingEffort).validate_python(selected)
        if selected and selected not in {"off", "default", "none"}
        else None
    )
    if profile.api == "anthropic-messages":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        if reasoning != "default":
            options["thinking"] = effort or False
        return AnthropicModel(
            profile.id, provider=AnthropicProvider(**route), settings=options
        )

    provider = OpenAIProvider(**route)
    if profile.api == "openai-completions" and is_deepseek(profile):
        from pydantic_ai.profiles import merge_profile
        from pydantic_ai.providers.deepseek import DeepSeekProvider

        compat = merge_profile(
            DeepSeekProvider.model_profile(profile.id), {"supports_thinking": True}
        )
        if reasoning != "default":
            enabled = bool(effort)
            # PA uses the profile for tool forcing, not the raw extra_body switch.
            compat["thinking_enabled_by_default"] = enabled
            options["extra_body"] = {
                "thinking": {"type": "enabled" if enabled else "disabled"}
            }
            if effort:
                options["openai_reasoning_effort"] = effort
        return OpenAIChatModel(
            profile.id, provider=provider, profile=compat, settings=options
        )
    if reasoning != "default":
        options["openai_reasoning_effort"] = effort or "none"
    if profile.api == "openai-responses":
        return OpenAIResponsesModel(profile.id, provider=provider, settings=options)
    return OpenAIChatModel(profile.id, provider=provider, settings=options)


async def probe_model(
    settings: Settings, profile: ModelProfile, *, test: bool = False
) -> dict:
    import asyncio

    from pydantic_ai import Agent

    try:
        async with asyncio.timeout(25), http_client(settings) as client:
            model = resolve_provider(client, profile)
            supported = profile.effort_ids
            if profile.reasoning_efforts is None and not supported:
                if is_deepseek(profile):
                    supported = ["off", "high", "max"]
                elif model.profile.get("supports_thinking"):
                    supported = ["low", "medium", "high"]
            if test:
                result = await Agent(model).run(
                    "Reply OK.", model_settings={"max_tokens": 128}
                )
                if not result.output.strip():
                    raise ValueError("empty output")
            return {
                "ok": True,
                "efforts": [{"id": e, "label": e} for e in supported],
                "context": profile.context_window,
            }
    except Exception:
        raise ValueError(
            "模型连接或配置验证失败，请检查模型 ID、地址、协议和密钥。"
        ) from None
