"""Ephemeral PostgreSQL for executable acceptance tests. Never uses project DSNs."""

import os
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager

import psycopg
from psycopg.rows import DictRow, dict_row


def until(check, what, seconds=45):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if result := check():
            return result
        time.sleep(0.2)
    raise TimeoutError(what)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=90).strip()


@contextmanager
def database(*, keep_port=False):
    port = ""
    if keep_port:
        # A random Docker host port is reassigned after a hard restart. Pin an
        # unused local port for the test that leaves the API process alive.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
    password = secrets.token_hex(20)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "-d",
            "-p",
            f"127.0.0.1:{port}:5432",
            "-e",
            "POSTGRES_PASSWORD",
            "-e",
            "POSTGRES_USER=orchmesh",
            "postgres:16.10",
        ],
        env={**os.environ, "POSTGRES_PASSWORD": password},
        text=True,
    ).strip()
    try:
        yield container, password
    finally:
        docker("rm", "-fv", container)


def connect(container, password):
    endpoint = docker("port", container, "5432/tcp")
    assert endpoint.startswith("127.0.0.1:")
    dsn = f"postgresql://orchmesh:{password}@{endpoint}/orchmesh"

    def ready() -> psycopg.Connection[DictRow] | None:
        try:
            return psycopg.Connection[DictRow].connect(
                dsn, autocommit=True, row_factory=dict_row, connect_timeout=2
            )
        except psycopg.OperationalError:
            return None

    return dsn, until(ready, "PostgreSQL did not recover")
