"""The optional search service has its own route and credential."""

import uuid
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, SecretStr

from .config import Settings
from .model_registry import write_private
from .models import check_endpoint


class SearchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    api: Literal["anthropic-messages", "dashscope"]
    model: str
    base_url: str
    api_key: SecretStr = SecretStr("")
    enabled: bool
    revision: str

    def validate_route(self) -> None:
        if not self.api_key.get_secret_value().strip():
            raise ValueError("请填写独立的搜索密钥。")
        if not self.base_url or not self.model.strip():
            raise ValueError("请补齐搜索地址和模型 ID。")
        check_endpoint(self.base_url)
        if self.api == "dashscope":
            url = urlsplit(self.base_url)
            if (
                url.scheme != "https"
                or not (url.hostname or "").endswith(".maas.aliyuncs.com")
                or url.port not in (None, 443)
                or url.path.rstrip("/") != "/api/v1"
            ):
                raise ValueError("百炼搜索需要工作区 HTTPS 地址，路径为 /api/v1。")

    def route(self) -> dict | None:
        if not self.enabled:
            return None
        try:
            self.validate_route()
        except ValueError:
            return None
        return {
            "endpoint": self.base_url.rstrip("/"),
            "model": self.model,
            # Preserve previous Anthropic task snapshots.
            **({"api": "dashscope"} if self.api == "dashscope" else {}),
        }

    def public(self) -> dict:
        status = "未启用"
        if self.enabled:
            try:
                self.validate_route()
                status = "已启用"
            except ValueError as error:
                status = str(error)
        elif self.revision == "environment" and (self.model or self.base_url):
            status = "未配置独立搜索密钥"
        data = self.model_dump(exclude={"api_key"})
        if self.base_url:
            try:
                check_endpoint(self.base_url)
            except ValueError:
                data["base_url"] = ""
        return {
            **data,
            "status": status,
            "enabled": self.route() is not None,
            "has_key": bool(self.api_key.get_secret_value().strip()),
        }


def load_search(settings: Settings) -> SearchConfig:
    path = settings.data_dir / "platform-search.json"
    if path.exists():
        return SearchConfig.model_validate_json(path.read_bytes())
    return SearchConfig(
        api=settings.search_api,
        base_url=settings.search_base_url,
        model=settings.search_model,
        api_key=settings.search_api_key,
        enabled=bool(settings.search_api_key.get_secret_value()),
        revision="environment",
    )


def save_search(
    settings: Settings, config: SearchConfig, previous: SearchConfig
) -> None:
    if config.enabled:
        if not config.api_key.get_secret_value():
            if (config.api, config.base_url) != (previous.api, previous.base_url):
                raise ValueError("更换搜索地址或协议时请重新输入密钥。")
            config.api_key = previous.api_key
        config.validate_route()
    else:
        config.api_key = SecretStr("")
        config.model = config.base_url = ""
    config.revision = str(uuid.uuid4())
    write_private(
        settings.data_dir / "platform-search.json",
        {**config.model_dump(), "api_key": config.api_key.get_secret_value()},
    )
