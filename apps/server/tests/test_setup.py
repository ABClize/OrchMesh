"""Provisioning must not require a root-owned application directory."""

import stat

import pytest

from orchmesh import cli, config


def isolate(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    sample = tmp_path / ".env.example"
    sample.write_text("ORCHMESH_DB_PASSWORD=\n")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(
        cli,
        "Settings",
        lambda: config.Settings(_env_file=env, data_dir=tmp_path / ".data"),
    )
    for key in ("ORCHMESH_DB_PASSWORD", "ORCHMESH_DATABASE_URL"):
        monkeypatch.delenv(key, raising=False)
    return env


def test_setup_requires_original_password_when_database_exists(tmp_path, monkeypatch):
    env = isolate(tmp_path, monkeypatch)
    pg = tmp_path / ".data/postgres"
    pg.mkdir(parents=True)
    (pg / "PG_VERSION").write_text("16")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **kw: pytest.fail("Compose"))
    with pytest.raises(SystemExit, match="恢复.*ORCHMESH_DB_PASSWORD"):
        cli.setup()
    assert not env.exists()


def test_start_checks_database_and_only_starts_managed_postgres(tmp_path, monkeypatch):
    from orchmesh import serve

    env = isolate(tmp_path, monkeypatch)
    monkeypatch.setattr(serve, "Settings", cli.Settings)
    calls = []

    def run(command, *, cwd, check):
        if "alembic" in command:
            raise SystemExit("migration")
        calls.append(command)

    monkeypatch.setattr(serve.subprocess, "run", run)
    with pytest.raises(SystemExit, match="make setup"):
        serve.serve()
    for settings in (
        "ORCHMESH_DATABASE_URL=postgresql://remote/managed",
        "ORCHMESH_DB_HOST=db\nORCHMESH_DB_PASSWORD=example",
    ):
        env.write_text(settings)
        with pytest.raises(SystemExit, match="migration"):
            serve.serve()
    assert not calls
    env.write_text("ORCHMESH_DB_PASSWORD=example")
    with pytest.raises(SystemExit, match="migration"):
        serve.serve(dev=True)
    assert calls == [["docker", "compose", "up", "-d", "--wait", "db"]]


@pytest.mark.parametrize(
    "dsn", ["invalid", "mysql://private/db", "postgresql://db:99999/db"]
)
def test_config_rejects_invalid_database_without_showing_value(
    tmp_path, monkeypatch, dsn
):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setitem(config.Settings.model_config, "env_file", None)
    monkeypatch.setenv("ORCHMESH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ORCHMESH_DATABASE_URL", dsn)
    with pytest.raises(SystemExit, match="ORCHMESH_DATABASE_URL") as result:
        cli.show_config()
    assert dsn not in str(result.value)


def test_setup_creates_the_private_parent_before_compose_and_reuses_credentials(
    monkeypatch, tmp_path
):
    env = isolate(tmp_path, monkeypatch)
    calls = []

    def compose(command, *, cwd, check):
        assert command[:3] == ["docker", "compose", "up"]
        assert check and cwd == tmp_path
        data = cwd / ".data"
        assert data.is_dir() and stat.S_IMODE(data.stat().st_mode) == 0o700
        calls.append(cli.Settings().db_password.get_secret_value())

    monkeypatch.setattr(cli.subprocess, "run", compose)
    cli.setup()
    cli.setup()
    assert len(calls) == 2 and calls[0] == calls[1] and len(calls[0]) >= 32
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_external_database_does_not_provision_a_second_postgres(monkeypatch, tmp_path):
    env = isolate(tmp_path, monkeypatch)
    custom = "ORCHMESH_DATABASE_URL=postgresql+psycopg://db.example/managed\n"
    env.write_text(custom)

    def unexpected(*args, **kwargs):
        raise AssertionError("Local PostgreSQL should not be started")

    monkeypatch.setattr(cli.subprocess, "run", unexpected)
    cli.setup()
    assert env.read_text() == custom


def test_explicit_test_database_overrides_alias_and_fallback(tmp_path, monkeypatch):
    other = "postgresql+psycopg://db.example/managed"
    dsn = "postgresql+psycopg://localhost:6543/disposable"
    monkeypatch.setenv("ORCHMESH_DATABASE_URL", other)
    assert config.Settings(_env_file=None).database_url == other
    for inherited in (True, False):
        if not inherited:
            monkeypatch.delenv("ORCHMESH_DATABASE_URL")
        settings = config.Settings(_env_file=None, data_dir=tmp_path, database_dsn=dsn)
        assert settings.database_url == dsn


def test_bundled_postgres_address_and_encoded_password(monkeypatch):
    monkeypatch.setenv("ORCHMESH_DB_HOST", "db")
    monkeypatch.setenv("ORCHMESH_DB_PORT", "5432")
    monkeypatch.setenv("ORCHMESH_DB_PASSWORD", "a@b/%")
    monkeypatch.delenv("ORCHMESH_DATABASE_URL", raising=False)
    assert config.Settings(_env_file=None).database_url == (
        "postgresql+psycopg://orchmesh:a%40b%2F%25@db:5432/orchmesh"
    )
