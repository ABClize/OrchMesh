"""Only the repository's local PostgreSQL is managed by the launcher."""

import subprocess

from .config import Settings


def check_local_password(settings: Settings) -> None:
    """Compose always binds the development cluster under the repository root."""
    from .config import ROOT

    if (
        settings.database_dsn.get_secret_value()
        or settings.db_password.get_secret_value()
    ):
        return
    cluster = ROOT / ".data/postgres"
    try:
        existing = cluster.exists() and any(cluster.iterdir())
    except OSError:
        # A Linux data directory may only be readable by the postgres UID.
        existing = True
    if existing:
        raise SystemExit(
            "检测到已有本地数据库，请恢复原 .env 中的 ORCHMESH_DB_PASSWORD。"
            "重新生成密码不能修改已有数据库。"
        )


def start_local_database() -> None:
    from .config import ROOT

    subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "db"], cwd=ROOT, check=True
    )
