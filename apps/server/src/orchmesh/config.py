import asyncio
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[4]


class ModelProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    key: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.-]+$")
    name: str = Field(min_length=1)
    id: str = Field(min_length=1)
    base_url: str
    api_key: SecretStr
    api: Literal["openai-completions", "openai-responses", "anthropic-messages"] = (
        "openai-completions"
    )
    reasoning_efforts: dict[str, str | None] | None = None
    thinking_format: Literal["deepseek"] | None = None
    provider: str = "project"
    supported_efforts: list[str] = Field(default_factory=list)
    context_window: int | None = Field(default=None, ge=1024)
    max_output_tokens: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_capacity(self):
        if (
            self.context_window is not None
            and self.max_output_tokens is not None
            and self.max_output_tokens >= self.context_window
        ):
            raise ValueError("输出上限必须小于上下文窗口，预留输入空间。")
        return self

    @property
    def effort_ids(self) -> list[str]:
        from .providers import provider_efforts

        if self.reasoning_efforts is not None:
            return list(self.reasoning_efforts)
        return provider_efforts(self) or self.supported_efforts

    def snapshot(self, reasoning: str) -> dict:
        return {
            "key": self.key,
            "provider": self.provider,
            "id": self.id,
            "name": self.name,
            "base_url": self.base_url,
            "api": self.api,
            "compat": {"thinkingFormat": self.thinking_format}
            if self.thinking_format
            else None,
            "efforts": False
            if self.reasoning_efforts == {}
            else self.reasoning_efforts,
            "reasoning": reasoning,
            **({"context_window": self.context_window} if self.context_window else {}),
            **(
                {"max_output_tokens": self.max_output_tokens}
                if self.max_output_tokens
                else {}
            ),
        }


class Settings(BaseSettings):
    _model_lock: asyncio.Lock = PrivateAttr(default_factory=asyncio.Lock)
    model_config = SettingsConfigDict(
        env_prefix="ORCHMESH_",
        validate_by_name=True,
        env_file=ROOT / ".env",
        extra="ignore",
        hide_input_in_errors=True,
    )
    data_dir: Path = ROOT / ".data"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    web_port: int = Field(default=5173, ge=1, le=65535)
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: SecretStr = SecretStr("")
    models: list[ModelProfile] = Field(default_factory=list)
    default_model: str = ""
    model_base_url: str = ""
    model_provider: str = "project"
    model_api: Literal[
        "openai-completions", "openai-responses", "anthropic-messages"
    ] = "openai-completions"
    model_api_key: SecretStr = SecretStr("")
    model_id: str = ""
    http_proxy: SecretStr = SecretStr("")
    no_proxy: str = "localhost,127.0.0.1,::1"
    public_dns_url: str = ""
    mcp_trusted_origins: list[str] = Field(default_factory=list)
    search_api: Literal["anthropic-messages", "dashscope"] = "anthropic-messages"
    search_api_key: SecretStr = SecretStr("")
    search_base_url: str = ""
    search_model: str = ""
    model_reasoning_efforts: dict[str, str | None] | None = None
    model_thinking_format: Literal["deepseek"] | None = None
    access_token_expire_minutes: int = Field(default=7 * 24 * 60, ge=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_retention_days: int = Field(default=30, ge=1)
    database_dsn: SecretStr = Field(
        default=SecretStr(""), validation_alias="ORCHMESH_DATABASE_URL"
    )
    db_password: SecretStr = SecretStr("")
    db_host: Literal["127.0.0.1", "db"] = "127.0.0.1"
    db_port: int = Field(default=5433, ge=1, le=65535)
    sandbox_socket: Path | None = None
    sandbox_image_dir: Path | None = None
    sandbox_dependency_hosts: list[str] = Field(default_factory=list)
    sandbox_memory_mib: int = Field(default=1024, ge=512, le=16384)
    sandbox_checkpoint_mib: int = Field(default=64, ge=1, le=512)
    skills_cli: Path = ROOT / "tools/skill-import/node_modules/skills/bin/cli.mjs"
    max_active_runs: int = Field(default=4, ge=1)
    max_active_sandboxes: int = Field(default=4, ge=1, le=128)
    max_tasks_per_root: int = Field(default=32, ge=1, le=128)
    task_request_limit: int = Field(default=50, ge=1, le=2000)
    question_timeout: int = Field(default=86400, ge=1)
    approval_timeout: int = Field(default=900, ge=1)
    mcp_trusted_tools: dict[str, list[str]] = Field(default_factory=dict)
    # Per exact URL: write tool -> trusted, read-only receipt query tool.
    mcp_receipt_tools: dict[str, dict[str, str]] = Field(default_factory=dict)

    run_timeout: int = Field(default=1800, ge=1)
    web_dir: Path = ROOT / "apps/web/dist"

    @field_validator("database_dsn")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        from sqlalchemy.engine import make_url
        from sqlalchemy.exc import ArgumentError

        raw = value.get_secret_value()
        if not raw:
            return value
        try:
            url = make_url(raw)
            if url.get_backend_name() == "sqlite":  # offline tests and imports
                return value
            if (
                url.drivername
                in ("postgresql", "postgresql+psycopg", "postgresql+asyncpg")
                and (url.host or url.database)
                and (url.port is None or 1 <= url.port <= 65535)
            ):
                return value
        except (ArgumentError, ValueError):
            pass
        raise ValueError("ORCHMESH_DATABASE_URL 需要有效的 PostgreSQL 连接地址")

    @field_validator("mcp_receipt_tools")
    @classmethod
    def distinct_receipt_tools(cls, values: dict[str, dict[str, str]]):
        for tools in values.values():
            if not all((*tools.keys(), *tools.values())) or tools.keys() & set(
                tools.values()
            ):
                raise ValueError("Receipt readers must be distinct from write tools")
        return values

    @field_validator("public_dns_url")
    @classmethod
    def public_resolver(cls, value: str):
        from urllib.parse import urlsplit

        if not value:
            return value
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.fragment
            or parsed.query
        ):
            raise ValueError("Use an HTTPS URL for the public DNS JSON endpoint")
        return value

    @field_validator("mcp_trusted_origins")
    @classmethod
    def private_endpoints(cls, values: list[str]):
        import httpx2

        result = []
        for value in values:
            try:
                url = httpx2.URL(value)
            except httpx2.InvalidURL:
                raise ValueError("Invalid MCP origin") from None
            if (
                url.scheme not in {"http", "https"}
                or not url.host
                or url.userinfo
                or url.raw_path != b"/"
                or url.fragment
            ):
                raise ValueError("Use an exact MCP origin without path or credentials")
            result.append(str(url).rstrip("/"))
        return result

    @field_validator("sandbox_dependency_hosts")
    @classmethod
    def dependency_hosts(cls, values):
        import re

        for value in values:
            if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}", value):
                raise ValueError("Explicit package registry domains only")
        return sorted(set(values))

    def model_catalog(self) -> tuple[list[ModelProfile], str, str]:
        from .model_registry import stored_catalog

        stored = stored_catalog(self)
        if stored is not None:
            return stored
        profiles = self.models
        if not profiles and self.model_id:
            profiles = [
                ModelProfile(
                    key="default",
                    name=self.model_id,
                    id=self.model_id,
                    base_url=self.model_base_url,
                    api_key=self.model_api_key,
                    api=self.model_api,
                    provider=self.model_provider,
                    reasoning_efforts=self.model_reasoning_efforts,
                    thinking_format=self.model_thinking_format,
                )
            ]
        default = (self.default_model or profiles[0].key) if profiles else ""
        return profiles, default, "environment"

    def model_profiles(self) -> list[ModelProfile]:
        return self.model_catalog()[0]

    def resolve_model(self, key: str | None = None) -> ModelProfile:
        profiles, default, _ = self.model_catalog()
        selected = key or default
        for profile in profiles:
            if profile.key == selected:
                return profile
        raise ValueError("Selected model is not configured")

    @property
    def database_url(self) -> str:
        if self.database_dsn.get_secret_value():
            return self.database_dsn.get_secret_value()
        if self.db_password.get_secret_value():
            from urllib.parse import quote

            password = quote(self.db_password.get_secret_value(), safe="")
            return (
                f"postgresql+psycopg://orchmesh:{password}"
                f"@{self.db_host}:{self.db_port}/orchmesh"
            )
        return f"sqlite+aiosqlite:///{self.data_dir}/platform.sqlite3"

    def secret(self) -> str:
        # Generated once locally; never ship a default JWT signing secret.
        self.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.data_dir / "jwt-secret"
        try:
            with path.open("x") as stream:
                path.chmod(0o600)
                import secrets

                stream.write(secrets.token_urlsafe(48))
        except FileExistsError:
            pass
        return path.read_text()
