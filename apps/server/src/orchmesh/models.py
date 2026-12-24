"""Resolve provider settings and credentials at the Pydantic AI boundary."""

from urllib.parse import urlsplit

from .config import ModelProfile, Settings
from .providers import vendor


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
        validate_profile(profile)


def check_endpoint(address: str) -> None:
    try:
        url = urlsplit(address)
        if (
            url.scheme in {"http", "https"}
            and url.hostname
            and url.username is None
            and url.port != 0
            and not any(c.isspace() or c in "\\?#{}" for c in address)
            and not url.path.rstrip("/").endswith(
                ("/chat/completions", "/responses", "/messages")
            )
        ):
            return
    except ValueError:
        pass
    raise ValueError("请填写 HTTP(S) 基础地址，去掉认证信息、查询参数和请求端点。")


def validate_profile(profile: ModelProfile) -> None:
    check_endpoint(profile.base_url)
    url = urlsplit(profile.base_url)
    if url.hostname == "api.anthropic.com" and profile.api != "anthropic-messages":
        raise ValueError("Anthropic 官方地址请选择 Anthropic Messages。")
    if url.hostname == "api.openai.com" and profile.api == "anthropic-messages":
        raise ValueError("OpenAI 官方地址请选择 Chat Completions 或 Responses。")
    if (
        vendor(profile) == "alibaba"
        and profile.api == "openai-completions"
        and url.path.rstrip("/") == "/api/v1"
    ):
        raise ValueError("百炼聊天请使用 /compatible-mode/v1，/api/v1 用于原生接口。")
    if not profile.api_key.get_secret_value().strip():
        raise ValueError("请输入 API 密钥。")
    if not profile.name.strip() or not profile.id.strip():
        raise ValueError("请输入模型名称和 ID。")
    levels = {"off", "minimal", "low", "medium", "high", "xhigh", "max"}
    mapping = profile.reasoning_efforts or {}
    if set(profile.effort_ids) - levels or set(mapping.values()) - levels - {
        None,
        "none",
    }:
        raise ValueError("思考强度无效，请检查选项和对应的请求值。")


def http_client(settings: Settings):
    import httpx2

    from .proxy import proxy_mounts

    return httpx2.AsyncClient(
        mounts=proxy_mounts(settings),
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
        route["base_url"] = profile.base_url.rstrip("/").removesuffix("/v1")
        return AnthropicModel(
            profile.id, provider=AnthropicProvider(**route), settings=options
        )

    from pydantic_ai.profiles import merge_profile
    from pydantic_ai.profiles.openai import OpenAIModelProfile
    from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

    service = vendor(profile)
    if profile.api == "openai-responses":
        if reasoning != "default":
            options["openai_reasoning_effort"] = effort or "none"
        return OpenAIResponsesModel(
            profile.id, provider=OpenAIProvider(**route), settings=options
        )
    if service == "deepseek":
        from pydantic_ai.providers.deepseek import DeepSeekProvider

        provider = DeepSeekProvider(**route)
        compat = merge_profile(
            provider.model_profile(profile.id), {"supports_thinking": True}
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
    if service == "zai":
        from pydantic_ai.models.zai import ZaiModel, ZaiModelSettings
        from pydantic_ai.providers.zai import ZaiProvider

        provider = ZaiProvider(**route)
        compat = merge_profile(
            provider.model_profile(profile.id),
            OpenAIModelProfile(
                supports_forced_tool_choice=False,
                openai_chat_supports_max_completion_tokens=False,
            ),
        )
        glm: ZaiModelSettings = {}
        if profile.max_output_tokens:
            glm["max_tokens"] = profile.max_output_tokens
        if reasoning != "default":
            glm["thinking"] = effort or False
        return ZaiModel(profile.id, provider=provider, profile=compat, settings=glm)
    if service == "moonshot":
        from pydantic_ai.providers.moonshotai import MoonshotAIProvider

        provider = MoonshotAIProvider(**route)
        if reasoning != "default":
            if profile.id.lower().startswith(("kimi-k2.5", "kimi-k2.6")):
                options["extra_body"] = {
                    "thinking": {"type": "enabled" if effort else "disabled"}
                }
            else:
                options["thinking"] = effort or False
        return OpenAIChatModel(profile.id, provider=provider, settings=options)
    if service in {"alibaba", "minimax"}:
        from pydantic_ai.profiles.minimax import minimax_model_profile
        from pydantic_ai.providers.alibaba import AlibabaProvider

        if service == "alibaba":
            provider = AlibabaProvider(**route)
            base = provider.model_profile(profile.id)
            if reasoning != "default":
                options["extra_body"] = {"enable_thinking": bool(effort)}
        else:
            provider = OpenAICompatibleProvider("minimax", **route)
            base = minimax_model_profile(profile.id)
        if effort:
            options["openai_reasoning_effort"] = effort
        compat = merge_profile(
            base,
            OpenAIModelProfile(
                supports_forced_tool_choice=False,
                openai_chat_thinking_field="reasoning_content",
                openai_chat_send_back_thinking_parts="field",
            ),
        )
        return OpenAIChatModel(
            profile.id, provider=provider, profile=compat, settings=options
        )
    provider = (
        OpenAIProvider(**route)
        if service == "openai"
        else OpenAICompatibleProvider(
            urlsplit(profile.base_url).hostname or service, **route
        )
    )
    if reasoning != "default":
        options["openai_reasoning_effort"] = effort or "none"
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
