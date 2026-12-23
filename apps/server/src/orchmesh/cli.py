import argparse
import asyncio
import getpass
import os
import subprocess

from .accounts import UserCreate, create_account
from .config import Settings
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
    if not path.exists():
        path.write_text((ROOT / ".env.example").read_text())
        path.chmod(0o600)
    settings = Settings()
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
    subprocess.run(
        ["docker", "compose", "up", "-d", "--wait", "db"], cwd=ROOT, check=True
    )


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
    elif args.command == "import-legacy":
        from .import_legacy import migrate

        print(asyncio.run(migrate(Settings())))
    elif args.command == "finalize-restore":
        asyncio.run(finalize_restore(Settings(), args.database))
    elif args.command == "audit-workspace":
        asyncio.run(audit_workspace(Settings(), args.database))
