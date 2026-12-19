"""Test the v1 drain gate, all-or-nothing migration and the v2 SQLAlchemy schema."""

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from postgres import connect, database

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "apps/server"


def isolated_settings(dsn, folder):
    isolated = {k: v for k, v in os.environ.items() if not k.startswith("ORCHMESH_")}
    return {
        **isolated,
        "ORCHMESH_DATABASE_URL": dsn.replace("postgresql://", "postgresql+psycopg://"),
        "ORCHMESH_DATA_DIR": str(folder),
        "ORCHMESH_BOOTSTRAP_ADMIN_EMAIL": "",
        "ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD": "",
        "ORCHMESH_DB_PASSWORD": "",
        "ORCHMESH_MODEL_API_KEY": "",
        "ORCHMESH_SEARCH_API_KEY": "",
        "ORCHMESH_MODELS": "[]",
    }


def migrate(env, *args, expect=None):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        env=env,
        cwd=SERVER,
        stderr=subprocess.STDOUT,
        stdout=subprocess.PIPE,
        text=True,
        timeout=90,
    )
    if expect:
        assert result.returncode and expect in result.stdout, result.stdout[-1800:]
    elif result.returncode:
        raise RuntimeError(result.stdout[-1800:])


def run():
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        dsn, conn = connect(*pg)
        env = isolated_settings(dsn, folder)
        migrate(env, "upgrade", "q20261106_container")
        owner = uuid.uuid4()
        with conn:
            conn.execute(
                """INSERT INTO conversation
                (id, user_id, title, pinned, archived, legacy,
                 legacy_messages, creator, created_at)
                VALUES ('one', %s, 'price', false, false, false, '[]', false,
                  now()::text)""",
                (owner,),
            )
            conn.execute(
                """INSERT INTO task (
                id,owner_id,request_id,conversation_id,root_id,definition,prompt,
                context,model,status,messages,questions,sandbox,revision,created_at)
                VALUES ('t',%s,'k','one','t','{}','quote','[]','{}','waiting',
                        '[{"text":"hello"}]','[]',false,1,now()::text)""",
                (owner,),
            )
            migrate(env, "upgrade", "head", expect="Drain v1 tasks")
            assert (
                conn.execute("select status from task").fetchone()["status"]
                == "waiting"
            )
            conn.execute("UPDATE task SET status='completed'")
            migrate(env, "upgrade", "head")
            row = conn.execute(
                """SELECT task.id, outcome, request_body, t.messages, c.legacy
                FROM task JOIN task_input i ON i.task_id=task.id
                JOIN task_v1_archive t ON t.id=task.id
                JOIN conversation c ON c.id=task.conversation_id
                WHERE task.owner_id=%s""",
                (owner,),
            ).fetchone()
            assert row == {
                "id": "t",
                "outcome": "succeeded",
                "request_body": {"prompt": "quote"},
                "messages": [{"text": "hello"}],
                "legacy": True,
            }, row
            migrate(env, "check")
            print("PASS migration, live-task guard, v1 archive and schema check")


if __name__ == "__main__":
    run()
