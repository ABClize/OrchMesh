"""Exercise the deployment entry point without starting containers."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXTERNAL = "postgresql+psycopg://user:secret@example.org/production"


@pytest.fixture(autouse=True)
def isolated_deployment(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("deploy").mkdir()
    for path in (ROOT / "deploy").iterdir():
        if path.name in {"compose", "backup"} or path.name.endswith(".yaml"):
            shutil.copy2(path, "deploy")
    for key in list(os.environ):
        if key.startswith(("ORCHMESH_", "COMPOSE_")):
            monkeypatch.delenv(key)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", f"unix://{tmp_path}/unavailable.sock")


@pytest.fixture
def production(tmp_path, monkeypatch):
    if (
        not shutil.which("docker")
        or subprocess.run(
            ["docker", "compose", "version"], capture_output=True, cwd=tmp_path
        ).returncode
    ):
        pytest.skip("Docker Compose is unavailable")
    path = tmp_path / "production.env"
    path.write_text(
        "ORCHMESH_UID=1000\nORCHMESH_GID=1000\nORCHMESH_DOCKER_GID=123\n"
        f"ORCHMESH_DATA_DIR={tmp_path}/production\n"
        f"ORCHMESH_DATABASE_URL='{EXTERNAL}'\nORCHMESH_DB_PASSWORD=stale\n"
    )
    monkeypatch.setenv("ORCHMESH_ENV_FILE", str(path))
    return path


def test_raw_compose_cannot_silently_select_bundled_db(production):
    result = subprocess.run(
        ["docker", "compose", "-f", "deploy/compose.yaml", "config", "--services"],
        capture_output=True,
        text=True,
    )
    assert result.returncode and "./deploy/compose" in result.stderr


def test_external_url_wins_despite_development_settings(production, monkeypatch):
    Path(".env").write_text("ORCHMESH_DATABASE_URL=development\n")
    monkeypatch.setenv("ORCHMESH_DATABASE_URL", "")
    monkeypatch.setenv("ORCHMESH_DATA_DIR", "/wrong")
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "development")
    compose = json.loads(
        subprocess.check_output(["./deploy/compose", "config", "--format", "json"])
    )
    assert compose["name"] == "orchmesh-production"
    services = compose["services"]
    assert set(services) == {"app", "runner"}
    env = services["app"]["environment"]
    assert env["ORCHMESH_DATABASE_URL"] == EXTERNAL
    assert env["ORCHMESH_DATA_DIR"] == str(production.parent / "production")
    assert not env["ORCHMESH_DB_PASSWORD"]
    assert "ORCHMESH_DATABASE_URL" not in services["runner"]["environment"]


def test_default_production_file_selects_bundled_db_and_waits_for_readiness(
    production, monkeypatch
):
    if not os.environ.get("DOCKER_CONFIG"):
        monkeypatch.setenv("DOCKER_CONFIG", str(Path.home() / ".docker"))
    monkeypatch.setenv("HOME", str(production.parent))
    monkeypatch.delenv("ORCHMESH_ENV_FILE")
    monkeypatch.setenv("ORCHMESH_DATABASE_URL", EXTERNAL)
    target = Path.home() / ".config/orchmesh/production.env"
    target.parent.mkdir(parents=True)
    target.write_text(production.read_text().replace(EXTERNAL, ""))
    compose = json.loads(
        subprocess.check_output(["./deploy/compose", "config", "--format", "json"])
    )
    services = compose["services"]
    assert services["db"]["environment"]["POSTGRES_PASSWORD"] == "stale"
    app = services["app"]
    assert app["environment"]["ORCHMESH_DB_HOST"] == "db"
    assert app["environment"]["ORCHMESH_DB_PASSWORD"] == "stale"
    assert "/api/ready" in " ".join(app["healthcheck"]["test"])


def test_development_archive_restores_config_without_following_data_links(tmp_path):
    data = tmp_path / "private data"
    data.mkdir()
    (data / "jwt-secret").write_text("original")
    (data / "outside").symlink_to(tmp_path)
    config = tmp_path / "linked.env"
    config.write_text(
        f"ORCHMESH_DATA_DIR='{data}'\nORCHMESH_DATABASE_URL='{EXTERNAL}'\n"
    )
    Path(".env").symlink_to(config)
    backup = tmp_path / "backup"
    subprocess.run(
        [sys.executable, "deploy/backup", "development", backup, "--files-only"],
        check=True,
    )
    with tarfile.open(backup / "local.tar") as archive:
        assert archive.getmember(".env").isfile()
        assert archive.getmember(".data/outside").issym()
        archive.extractall("restore", filter="tar")
    assert Path("restore/.env").read_bytes() == config.read_bytes()
    assert Path("restore/.data/jwt-secret").read_text() == "original"
    assert backup.stat().st_mode & 0o077 == 0


def test_external_production_backup_requires_a_separate_database_snapshot(
    production, monkeypatch
):
    data = production.parent / "production"
    data.mkdir()
    (data / "jwt-secret").write_text("prod-key")
    Path(".env").write_text("ORCHMESH_DB_PASSWORD=development\n")
    monkeypatch.setenv("ORCHMESH_DATABASE_URL", "")
    monkeypatch.setenv("ORCHMESH_DATA_DIR", str(production.parent / "development"))
    backup = production.parent / "backup"
    command = [sys.executable, "deploy/backup", "production", backup]
    refused = subprocess.run(command, capture_output=True, text=True)
    assert refused.returncode and "--files-only" in refused.stderr
    assert not backup.exists()
    subprocess.run([*command, "--files-only"], check=True)
    with tarfile.open(backup / "local.tar") as archive:
        archive.extractall("restore", filter="data")
    assert Path("restore/.env").read_bytes() == production.read_bytes()
    assert Path("restore/.data/jwt-secret").read_text() == "prod-key"
    assert not (backup / "platform.dump").exists()
    assert "外部数据库" in (backup / "FILES_ONLY").read_text()


@pytest.mark.parametrize("environment", ["development", "production"])
def test_bundled_backup_checks_the_matching_dump_and_excludes_live_postgres(
    production, monkeypatch, environment
):
    production.write_text(production.read_text().replace(EXTERNAL, ""))
    data = production.parent / (
        ".data" if environment == "development" else "production"
    )
    if environment == "development":
        Path("linked-data").mkdir()
        data.symlink_to("linked-data")
    else:
        data.mkdir()
    (data / "jwt-secret").write_text("instance")
    (data / "postgres").mkdir()
    (data / "postgres/PG_VERSION").write_text("16")
    Path(".env").write_text(f"ORCHMESH_DB_PASSWORD=dev\nORCHMESH_DATA_DIR={data}\n")

    # Only config may reach Docker. Make pg_dump identify the selected project.
    monkeypatch.setenv("DOCKER_CLI", shutil.which("docker"))
    Path("docker").write_text(
        """#!/bin/sh
case "$*" in
  *" config "*) exec "$DOCKER_CLI" "$@" ;;
  *" exec -T db pg_dump -U orchmesh -Fc orchmesh")
    case "$*" in
      *" -f deploy/compose.yaml "*) echo production ;;
      *) echo development ;;
    esac ;;
  *" exec -T db pg_restore --list") grep -xE 'development|production' ;;
  *) exit 99 ;;
esac
"""
    )
    Path("docker").chmod(0o700)
    monkeypatch.setenv("PATH", f"{production.parent}:{os.environ['PATH']}")
    subprocess.run([sys.executable, "deploy/backup", environment, "backup"], check=True)
    assert Path("backup/platform.dump").read_text().strip() == environment
    assert Path("backup/contents").read_text().strip() == environment
    checksums = Path("backup/SHA256SUMS").read_text()
    assert "platform.dump" in checksums and "local.tar" in checksums
    with tarfile.open("backup/local.tar") as archive:
        assert (".data/postgres/PG_VERSION" in archive.getnames()) == (
            environment == "production"
        )


def test_backup_refuses_missing_key_or_overwrite(production):
    data = production.parent / "production"
    data.mkdir()
    command = [sys.executable, "deploy/backup", "production", "backup", "--files-only"]
    failed = subprocess.run(command, capture_output=True, text=True)
    assert failed.returncode and "jwt-secret" in failed.stderr
    assert not Path("backup").exists()
    (data / "jwt-secret").write_text("original")
    Path("backup").mkdir()
    Path("backup/local.tar").write_bytes(b"previous")
    assert subprocess.run(command, capture_output=True).returncode
    assert Path("backup/local.tar").read_bytes() == b"previous"


def test_backup_refuses_to_write_secrets_inside_checkout(production):
    Path(".git").mkdir()
    data = production.parent / "production"
    data.mkdir()
    (data / "jwt-secret").write_text("secret")
    result = subprocess.run(
        [sys.executable, "deploy/backup", "production", "backup", "--files-only"],
        capture_output=True,
        text=True,
    )
    assert result.returncode and "仓库" in result.stderr
    assert not Path("backup").exists()


def test_init_preserves_existing_credentials_and_refuses_old_volume(
    tmp_path, monkeypatch
):
    config = tmp_path / "config/production.env"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ORCHMESH_ENV_FILE", str(config))
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    Path("docker").write_text(
        """#!/bin/sh
case "$*" in
  "volume ls "*) echo "$VOLUME" ;;
  "run "*) echo 123 ;;
  *) exit 99 ;;
esac
"""
    )
    Path("docker").chmod(0o700)

    def initialize():
        return subprocess.run(
            ["./deploy/compose", "init"],
            input="first@example.org\n",
            capture_output=True,
            text=True,
        )

    monkeypatch.setenv("VOLUME", "orchmesh-production_postgres")
    assert initialize().returncode and not config.exists()
    monkeypatch.setenv("VOLUME", "")
    result = initialize()
    assert result.returncode == 0, result.stderr
    original = config.read_text()
    assert "ORCHMESH_BOOTSTRAP_ADMIN_EMAIL=first@example.org" in original
    assert config.stat().st_mode & 0o077 == 0
    initialize()
    assert config.read_text() == original
