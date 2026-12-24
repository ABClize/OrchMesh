import argparse
import asyncio
import getpass
import os
import subprocess

from .accounts import UserCreate, create_account
from .config import Settings
from .local_db import check_local_password, start_local_database
from .storage import Database


async def create_user(email: str):
    settings = Settings()
    settings.secret()
    db = Database(settings)
    password = getpass.getpass("Password (12+ characters): ")
    if password != getpass.getpass("Confirm password: "):
        raise SystemExit("Passwords do not match")
    try:
        async with db.sessions() as session:
            user = await create_account(
                session, UserCreate(email=email, password=password)
            )
            print(f"Created {user.email}; User ID: {user.id}")
    finally:
        await db.engine.dispose()


def setup():
    """Prepare dependencies elsewhere; generate local DB credentials once."""
    import secrets

    from .config import ROOT

    path = ROOT / ".env"
    settings = Settings()
    check_local_password(settings)
    if not path.exists():
        if path.is_symlink():
            raise SystemExit(".env 链接已失效，请先恢复原配置文件。")
        path.write_text((ROOT / ".env.example").read_text())
        path.chmod(0o600)
    settings.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if settings.database_dsn.get_secret_value():
        return
    # Create the parent as the service user before Docker creates the
    # ./.data/postgres bind mount. Compose always uses this path.
    (ROOT / ".data").mkdir(exist_ok=True, mode=0o700)
    if not settings.db_password.get_secret_value():
        lines = [
            line
            for line in path.read_text().splitlines()
            if line.partition("=")[0].strip() != "ORCHMESH_DB_PASSWORD"
        ]
        lines.append("ORCHMESH_DB_PASSWORD=" + secrets.token_urlsafe(32))
        path.write_text("\n".join(lines) + "\n")
        path.chmod(0o600)
    start_local_database()


def show_config() -> None:
    """Preview startup settings without opening the database or contacting providers."""
    from pydantic import ValidationError
    from pydantic_settings import SettingsError

    from .config import ROOT
    from .config_report import database_summary, model_label, proxy_summary
    from .model_registry import catalog_path
    from .models import validate_model
    from .platform.boxes import policy
    from .platform.tool_errors import PlatformToolError
    from .search_settings import load_search

    print("启动配置预览 · 未连接数据库、模型服务或 Docker")
    names = {
        name: str(field.validation_alias or f"ORCHMESH_{name.upper()}")
        for name, field in Settings.model_fields.items()
    }
    if not (ROOT / ".env").is_file():
        print("未找到 .env，可运行 make setup 或通过环境变量配置。")
    overrides = sorted(set(names.values()).intersection(k.upper() for k in os.environ))
    if overrides:
        print("优先使用进程环境变量", "、".join(overrides))
    try:
        settings = Settings()
    except ValidationError as exc:
        fields = {str(e["loc"][0]) for e in exc.errors() if e["loc"]}
        invalid = sorted(v for k, v in names.items() if k in fields or v in fields)
        raise SystemExit("请检查配置项 " + "、".join(invalid)) from None
    except (SettingsError, OSError, UnicodeError):
        raise SystemExit("无法读取配置，请检查 .env 权限、编码及 JSON 格式。") from None

    print(f"端口  应用 {settings.port}，开发前端 {settings.web_port}")
    check_local_password(settings)
    database, source = database_summary(settings)
    print(f"数据库  {database} · {source}")

    try:
        UserCreate(
            email=settings.bootstrap_admin_email,
            password=settings.bootstrap_admin_password.get_secret_value(),
        )
        print("初始管理员  邮箱和密码格式有效，不修改已有账号")
    except ValidationError as exc:
        missing = [
            "ORCHMESH_BOOTSTRAP_ADMIN_EMAIL"
            if error["loc"] == ("email",)
            else "ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD（至少 12 位）"
            for error in exc.errors()
        ]
        print("初始管理员  新库请检查", "、".join(missing))

    if catalog_path(settings).exists():
        source = "管理后台（优先于环境配置）"
    elif settings.models:
        source = "ORCHMESH_MODELS（优先于单模型配置）"
    else:
        source = "环境变量或 .env"
        provided = {
            "ORCHMESH_MODEL_ID": settings.model_id,
            "ORCHMESH_MODEL_BASE_URL": settings.model_base_url,
            "ORCHMESH_MODEL_API_KEY": settings.model_api_key.get_secret_value(),
        }
        if any(provided.values()) and not all(provided.values()):
            missing = [key for key, value in provided.items() if not value]
            raise SystemExit("单模型配置缺少 " + "、".join(missing))
    try:
        validate_model(settings)
        if settings.model_profiles():
            model = settings.resolve_model()
            print(f"默认模型  {model_label(model)}，来源为{source}")
            if model.reasoning_efforts == {}:
                print("思考强度  已配置 {} 隐藏选项，使用模型默认设置")
            elif model.effort_ids:
                print("思考强度  可选", " / ".join(model.effort_ids))
        else:
            print("默认模型  未配置，可先登录管理后台添加模型")
    except (ValueError, OSError, KeyError, TypeError):
        raise SystemExit(
            f"默认模型  {source}无效，请检查模型地址、密钥、ID 和默认选择"
        ) from None

    try:
        search = load_search(settings).public()
    except (ValueError, OSError):
        raise SystemExit("搜索配置不可读，请检查 platform-search.json。") from None
    source = "管理后台" if search["revision"] != "environment" else "环境变量或 .env"
    state = search["status"]
    if search["enabled"]:
        state += f" · {search['api']} · {search['model']}"
    elif search["revision"] == "environment":
        state += "（可选，可在管理后台配置）"
    print(f"网页搜索  {state} · {source}")
    print("模型与搜索代理 ", proxy_summary(settings))
    try:
        policy(settings)
        print(f"沙盒  镜像清单有效，最多 {settings.max_active_sandboxes} 个同时运行")
    except PlatformToolError as exc:
        print("沙盒 ", exc.public_message)


def build_image(settings: Settings):
    """Pin both engine and image identity. No tag lookup on the request path."""
    import json
    import tempfile
    from pathlib import Path

    from .config import ROOT

    images = settings.data_dir.resolve() / "images"
    images.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=images) as folder:
        stage = Path(folder)
        tag = "orchmesh-sandbox:local"
        subprocess.run(
            [
                "docker",
                "buildx",
                "build",
                "--load",
                "--provenance=false",
                "--tag",
                tag,
                "--file",
                "deploy/sandbox.Dockerfile",
                ".",
            ],
            cwd=ROOT,
            check=True,
        )
        image = subprocess.check_output(
            ["docker", "image", "inspect", tag, "--format", "{{.Id}}"], text=True
        ).strip()
        engine = subprocess.check_output(
            ["docker", "info", "--format", "{{.ID}}"], text=True
        ).strip()
        target = images / ("runsc-" + image.removeprefix("sha256:") + "-" + engine)
        if not target.exists():
            manifest = stage / "manifest"
            manifest.mkdir()
            (manifest / "runtime.json").write_text(
                json.dumps({"image": image, "engine": engine})
            )
            manifest.rename(target)
        (stage / "current").symlink_to(target.name)
        (stage / "current").replace(images / "current")
        print(f"Installed gVisor sandbox {image} at {target}")


async def finalize_restore(settings: Settings, database: str) -> None:
    """Reset grants before opening an offline backup to traffic or DBOS recovery."""
    from cryptography.fernet import InvalidToken
    from dbos import DBOSClient
    from sqlalchemy import func, select

    from .platform.dispatch import ACTIVE_WORKFLOWS
    from .platform.mcp import reset_restored_connections
    from .platform.worker import runtime_lock
    from .storage import SandboxBinding, Task

    if not (settings.data_dir / "jwt-secret").is_file():
        raise SystemExit("Restore the original data directory and jwt-secret first")
    db = Database(settings)
    try:
        with runtime_lock(settings):
            async with db.sessions.begin() as session:
                if db.engine.dialect.name != "postgresql" or (
                    await session.scalar(select(func.current_database())) != database
                ):
                    raise SystemExit("Configured database is not the restore target")
                active = await session.scalar(
                    select(Task.id).where(Task.outcome.is_(None)).limit(1)
                )
                guest = await session.scalar(
                    select(SandboxBinding.task_id)
                    .where(SandboxBinding.released_at.is_(None))
                    .limit(1)
                )
                if active or guest:
                    raise SystemExit(
                        "Backup contains unfinished tasks or sandbox slots"
                    )
                client = DBOSClient(
                    system_database_url=settings.database_url,
                    lazy=True,
                    retry_connection_errors=False,
                )
                try:
                    if await client.list_workflows_async(
                        status=list(ACTIVE_WORKFLOWS),
                        limit=1,
                        load_input=False,
                        load_output=False,
                    ):
                        raise SystemExit("Backup contains unfinished DBOS workflows")
                finally:
                    client.destroy()
                await reset_restored_connections(session, settings)
    except BlockingIOError:
        raise SystemExit(
            "Stop the OrchMesh service before finalizing a restore"
        ) from None
    except InvalidToken:
        raise SystemExit("Restored MCP connection or original key is invalid") from None
    finally:
        await db.engine.dispose()
    print("Restored MCP connections disabled. Review and authorize them again.")


async def audit_workspace(settings: Settings, database: str) -> None:
    """Reconcile an offline installation without disclosing names or contents."""
    import json
    from dataclasses import asdict

    from sqlalchemy import func, select, text
    from sqlalchemy.exc import SQLAlchemyError

    from .platform.worker import runtime_lock
    from .platform.workspace_audit import audit

    root = settings.data_dir.resolve()
    lock = root / "runtime.lock"
    if lock.is_symlink() or not lock.is_file():
        raise SystemExit("Check the configured data directory and runtime.lock")
    db = Database(settings)
    try:
        with runtime_lock(settings):
            if db.engine.dialect.name != "postgresql":
                raise SystemExit("Workspace audit requires PostgreSQL")
            async with db.sessions() as session:
                await session.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                )
                if await session.scalar(select(func.current_database())) != database:
                    raise SystemExit("Configured database is not the audit target")
                report = await audit(session, root)
    except BlockingIOError:
        raise SystemExit("Stop the OrchMesh service before auditing") from None
    except (OSError, SQLAlchemyError, ValueError, KeyError, TypeError):
        raise SystemExit(
            "Workspace audit incomplete, verify storage and schema"
        ) from None
    finally:
        await db.engine.dispose()
    print(json.dumps(asdict(report), sort_keys=True))
    if report.invalid or report.missing:
        raise SystemExit(1)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="OrchMesh local administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("dev")
    sub.add_parser("build-image")
    sub.add_parser("sandbox-runner")
    create = sub.add_parser("create-user")
    create.add_argument("email")
    sub.add_parser("setup")
    sub.add_parser("config", help="查看下次启动使用的配置和缺项")
    sub.add_parser("import-legacy")
    restore = sub.add_parser(
        "finalize-restore", help="Reset offline restored MCP grants"
    )
    restore.add_argument(
        "database", help="Expected name of the configured PostgreSQL database"
    )
    audit = sub.add_parser(
        "audit-workspace", help="Check offline workspace and delivery files (read-only)"
    )
    audit.add_argument(
        "database", help="Expected name of the configured PostgreSQL database"
    )
    args = parser.parse_args()
    if args.command in ("run", "dev"):
        from .serve import serve

        serve(dev=args.command == "dev")
    elif args.command == "sandbox-runner":
        from .platform.runner import serve

        asyncio.run(serve(Settings()))
    elif args.command == "build-image":
        build_image(Settings())
    elif args.command == "create-user":
        asyncio.run(create_user(args.email))
    elif args.command == "setup":
        setup()
    elif args.command == "config":
        show_config()
    elif args.command == "import-legacy":
        from .import_legacy import migrate

        print(asyncio.run(migrate(Settings())))
    elif args.command == "finalize-restore":
        asyncio.run(finalize_restore(Settings(), args.database))
    elif args.command == "audit-workspace":
        asyncio.run(audit_workspace(Settings(), args.database))
