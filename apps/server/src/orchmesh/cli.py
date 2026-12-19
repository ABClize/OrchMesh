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
    """Build an OCI layout once. Runtime workers never need a Docker socket."""
    import hashlib
    import tarfile
    import tempfile
    from pathlib import Path

    from .config import ROOT

    images = settings.data_dir.resolve() / "images"
    images.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=images) as folder:
        stage = Path(folder)
        archive = stage / "base.tar"
        with (ROOT / "deploy/sandbox.Dockerfile").open("rb") as dockerfile:
            subprocess.run(
                [
                    "docker",
                    "buildx",
                    "build",
                    "--provenance=false",
                    "--output",
                    f"type=oci,dest={archive}",
                    "-",
                ],
                stdin=dockerfile,
                cwd=stage,
                check=True,
            )
        root = stage / "oci"
        with tarfile.open(archive) as tar:
            tar.extractall(root, filter="data")
        digest = hashlib.sha256((root / "index.json").read_bytes()).hexdigest()
        target = images / digest
        if not target.exists():
            root.rename(target)
        (stage / "current").symlink_to(digest)
        (stage / "current").replace(images / "current")
        print(f"Installed BoxLite image {digest} at {target}")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="OrchMesh local administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run")
    sub.add_parser("dev")
    sub.add_parser("build-image")
    create = sub.add_parser("create-user")
    create.add_argument("email")
    sub.add_parser("setup")
    sub.add_parser("import-legacy")
    args = parser.parse_args()
    if args.command in ("run", "dev"):
        from .serve import serve

        serve(dev=args.command == "dev")
    elif args.command == "build-image":
        build_image(Settings())
    elif args.command == "create-user":
        asyncio.run(create_user(args.email))
    elif args.command == "setup":
        setup()
    elif args.command == "import-legacy":
        from .import_legacy import migrate

        print(asyncio.run(migrate(Settings())))
