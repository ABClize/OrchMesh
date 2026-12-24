"""Service presets and Chat Completions capabilities. Never select a credential."""

from urllib.parse import urlsplit

from .config import ModelProfile

# Presets only fill an editor. Requests always use the configured endpoint.
PRESETS = [
    {"key": key, "name": name, "base_url": address, "api": protocol}
    for key, name, address, protocol in (
        ("project", "自动识别 / 自定义", "", "openai-completions"),
        ("alibaba", "阿里云百炼", "", "openai-completions"),
        ("openai", "OpenAI", "https://api.openai.com/v1", "openai-responses"),
        ("anthropic", "Anthropic", "https://api.anthropic.com", "anthropic-messages"),
        ("deepseek", "DeepSeek", "https://api.deepseek.com", "openai-completions"),
        ("moonshot", "Kimi", "https://api.moonshot.cn/v1", "openai-completions"),
        (
            "zai",
            "智谱 GLM",
            "https://open.bigmodel.cn/api/paas/v4",
            "openai-completions",
        ),
        ("minimax", "MiniMax", "https://api.minimax.cn/v1", "openai-completions"),
        (
            "google",
            "Gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "openai-completions",
        ),
    )
]
_HOSTS = {
    urlsplit(p["base_url"]).hostname: p["key"] for p in PRESETS if p["base_url"]
} | {
    "dashscope.aliyuncs.com": "alibaba",
    "dashscope-intl.aliyuncs.com": "alibaba",
    "dashscope-us.aliyuncs.com": "alibaba",
    "api.moonshot.ai": "moonshot",
    "api.z.ai": "zai",
    "api.minimaxi.com": "minimax",
    "api.minimax.io": "minimax",
}


def vendor(profile: ModelProfile) -> str:
    if profile.thinking_format == "deepseek":
        return "deepseek"
    # Existing installations often used "openai" as a protocol label.
    # The actual service determines wire quirks. Gateways use the explicit hint.
    host = urlsplit(profile.base_url).hostname or ""
    if host.endswith(".maas.aliyuncs.com"):
        return "alibaba"
    return _HOSTS.get(host, profile.provider)


def provider_efforts(profile: ModelProfile) -> list[str]:
    """Expose distinct levels only on routes where the wire format is known."""
    service = vendor(profile)
    if profile.api == "anthropic-messages":
        from pydantic_ai.providers.anthropic import AnthropicProvider

        info = AnthropicProvider.model_profile(profile.id) or {}
        if info.get("supports_thinking"):
            return ["low", "medium", "high"]
        return []
    if service == "openai":
        from pydantic_ai.providers.openai import OpenAIProvider

        caps = OpenAIProvider.model_profile(profile.id) or {}
        if not caps.get("supports_thinking"):
            return []
        allowed = caps.get("openai_reasoning_efforts")
        if allowed is None:
            return ["low", "medium", "high"]
        levels = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
        return ["off" if k == "none" else k for k in levels if k in allowed]
    if profile.api != "openai-completions":
        return []
    name = profile.id.lower()
    match service:
        case "alibaba":
            if name.startswith(("qwen4-max", "qwen4-35b")):
                return ["off", "low", "high", "xhigh"]
            if name.startswith(("qwen3.8-max", "qwen3.8-flash")):
                return ["off", "low", "medium", "xhigh"]
        case "deepseek" if name.startswith(("deepseek-flash", "deepseek-v4")):
            return ["off", "low", "high", "max"]
        case "moonshot":
            if name.startswith("kimi-k3"):
                return ["low", "high", "max"]
            if name.startswith(("kimi-k2.5", "kimi-k2.6")):
                return ["off", "high"]
        case "zai":
            if name.startswith("glm-5.3"):
                return ["low", "high", "max"]
            if name.startswith("glm-5.2"):
                return ["off", "high", "max"]
            if name.startswith(("glm-4.5", "glm-4.6", "glm-4.7", "glm-5-")):
                return ["off", "high"]
        case "minimax" if name.startswith(("minimax-m4", "minimax-m3.1-flash")):
            return ["low", "medium", "high", "xhigh", "max"]
    return []
