"""Provisioning must not require a root-owned application directory."""

import stat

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
