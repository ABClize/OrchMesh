"""Allow-listed configuration summaries for administrators. No connection strings."""

import os

from .config import ModelProfile, Settings
from .providers import PRESETS, vendor
from .proxy import proxy_source


def proxy_summary(settings: Settings) -> str:
    try:
        return proxy_source(settings)
    except ValueError as error:
        return str(error)


def model_label(model: ModelProfile) -> str:
    key = vendor(model)
    name = next((p["name"] for p in PRESETS if p["key"] == key), key)
    if key == "project":
        name = "自定义"
    return f"{model.id}（{name} · {model.api}）"


def database_summary(settings: Settings) -> tuple[str, str]:
    if settings.database_dsn.get_secret_value():
        if settings.database_url.startswith("sqlite"):
            return "SQLite（仅供测试）", "ORCHMESH_DATABASE_URL"
        return "PostgreSQL（忽略本地数据库设置）", "ORCHMESH_DATABASE_URL"
    if settings.db_password.get_secret_value():
        mode = "内置" if settings.db_host == "db" else "本地"
        return f"{mode} PostgreSQL，端口 {settings.db_port}", "ORCHMESH_DB_PASSWORD"
    return "未配置 PostgreSQL，请运行 make setup 或设置 ORCHMESH_DATABASE_URL", "默认值"


def overview(
    settings: Settings,
    models: list[ModelProfile],
    default: str,
    revision: str,
    proxy: str,
) -> list[dict[str, str]]:
    def source(*names: str) -> str:
        return " / ".join(
            dict.fromkeys(
                "进程环境"
                if f"ORCHMESH_{name.upper()}" in os.environ
                else ".env"
                if name in settings.model_fields_set
                else "默认值"
                for name in names
            )
        )

    selected = next((p for p in models if p.key == default), None)
    model_source = "管理后台"
    if revision == "environment":
        field = "models" if settings.models else "model_id"
        model_source = (
            f"{source(field)} · ORCHMESH_{field.upper()}"
            if selected
            else "可在后台添加"
        )
    database, db_source = database_summary(settings)
    rows = [
        ("默认模型", model_label(selected) if selected else "未配置", model_source),
        ("数据库", database, db_source),
        ("监听地址", f"{settings.host}:{settings.port}", source("host", "port")),
        ("模型与搜索代理", proxy, "启动时读取"),
        (
            "并发上限",
            f"{settings.max_active_runs} 个模型轮次",
            source("max_active_runs"),
        ),
        (
            "沙盒",
            f"最多 {settings.max_active_sandboxes} 个，"
            f"每个 {settings.sandbox_memory_mib} MiB",
            source("max_active_sandboxes", "sandbox_memory_mib"),
        ),
        (
            "日志",
            f"{settings.log_level}，保留 {settings.log_retention_days} 天",
            source("log_level", "log_retention_days"),
        ),
    ]
    return [
        {"label": label, "value": value, "source": origin}
        for label, value, origin in rows
    ]
