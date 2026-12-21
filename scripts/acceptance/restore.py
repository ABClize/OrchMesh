"""Restore a drained service into a fresh PostgreSQL instance without its VM disks."""

import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from harness import api, call, model_server
from postgres import connect, database, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path


def scenario(root):
    data = root / "data"
    data.mkdir(mode=0o700)
    backup = root / "platform.dump"
    admin = secrets.token_urlsafe(24)
    marker = "saved-" + secrets.token_hex(12)
    env = {
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(image_path(Settings())),
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }

    def respond(user, seen, body):
        assert "ORIGINAL" in user
        if "FOLLOW_UP" in user:
            if "reopen" not in seen:
                return call("reopen", "read", path="working.txt")
            assert marker in seen["reopen"]
            return {"content": "recovered"}
        if "workspace" not in seen:
            return call("workspace", "load_capability", id="workspace")
        if "prepare" not in seen:
            return call(
                "prepare",
                "run_command",
                command=f"echo {marker} > working.txt && cp working.txt final.txt",
            )
        if "deliver" not in seen:
            return call("deliver", "present", files=[{"path": "final.txt"}])
        return {"content": "delivered"}

    with model_server(respond) as model:
        with database() as pg:
            dsn, db = connect(*pg)
            with db, api(data, model, admin, dsn, overrides=env) as app:
                account = app.get("me")["id"]
                server = app(
                    "mcp",
                    name="proof",
                    url="https://example.invalid/mcp",
                    token=secrets.token_urlsafe(24),
                )
                cid, tid = app.start("ORIGINAL", "one")
                delivered = app.wait(cid, tid)
                (artifact,) = delivered["artifacts"]
                snapshot = app.get(f"conversations/{cid}")
                original = guest(db, tid)
                until(
                    lambda: db.execute(
                        """
                    SELECT 1 FROM dbos.workflow_status
                    WHERE workflow_uuid=%s AND status='SUCCESS'
                """,
                        (tid,),
                    ).fetchone(),
                    "original DBOS workflow",
                )
            # Service is now offline. Dump every schema, not just application tables.
            with backup.open("xb") as out:
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        pg[0],
                        "pg_dump",
                        "-U",
                        "orchmesh",
                        "-Fc",
                        "orchmesh",
                    ],
                    stdout=out,
                    check=True,
                    timeout=90,
                )

        # No reference to the first PostgreSQL or the old guest disks will work.
        # Restore files to their original absolute path, as recorded by Artifact.
        old = data.rename(root / "old")
        shutil.copytree(
            old, data, ignore=shutil.ignore_patterns("boxlite", "grants", "logs")
        )
        assert not (data / "boxlite").exists()
        with database() as fresh:
            dsn, db = connect(*fresh)
            with backup.open("rb") as source:
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        fresh[0],
                        "pg_restore",
                        "-U",
                        "orchmesh",
                        "--single-transaction",
                        "--no-owner",
                        "-d",
                        "orchmesh",
                    ],
                    stdin=source,
                    check=True,
                    timeout=90,
                )
            with db, api(data, model, admin, dsn, overrides=env) as app:
                assert app.get("me")["id"] == account
                assert app.get("mcp") == [server] and server["has_credentials"]
                assert app.get(f"conversations/{cid}") == snapshot
                assert app.start("ORIGINAL", "one", cid) == (cid, tid)
                blob = app.client.get(
                    "workspace/file", params={"path": artifact["path"]}
                )
                assert blob.status_code == 200 and blob.text.strip() == marker
                _, follow = app.start("FOLLOW_UP", "two", cid)
                assert app.wait(cid, follow)["result"] == "recovered"
                assert guest(db, follow)["instance_id"] != original["instance_id"]
                assert model.actions == [
                    "workspace",
                    "prepare",
                    "deliver",
                    "delivered",
                    "reopen",
                    "recovered",
                ]
                print(
                    "PASS offline restore: account, encrypted MCP, history, download,"
                    " idempotency, new VM and checkpoint"
                )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        scenario(Path(folder))
