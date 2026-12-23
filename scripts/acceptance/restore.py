"""Restore a drained service into a fresh PostgreSQL instance without live sandboxes."""

import asyncio
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_publication import reader, register
from dbos import DBOSClient
from harness import api, call, model_server, service_env
from mcp_recovery import journal, journal_env
from postgres import connect, database, until
from sandbox_recovery import guest

from orchmesh.config import Settings
from orchmesh.platform.boxes import image_path


def finalize(env, target="orchmesh", *, refused=None):
    result = subprocess.run(
        [str(Path(sys.executable).with_name("orchmesh")), "finalize-restore", target],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if refused:
        assert result.returncode and refused in result.stderr, result.stderr
    else:
        assert not result.returncode, result.stderr


def probe(user, server):
    assert user(f"mcp/{server['id']}/probe", id=server["id"])["ok"]


def consent(user, path):
    check = user.get(path)
    assert not check["granted"] and check["confirmation"]
    proof = {k: check[k] for k in ("version_id", "confirmation")}
    grant = user.client.put(path, json=proof).raise_for_status().json()
    assert grant["granted"]
    return grant["grant_id"], proof


def scenario(root, url, effects, receipt):
    data = root / "data"
    data.mkdir(mode=0o700)
    backup = root / "platform.dump"
    admin = secrets.token_urlsafe(24)
    password = secrets.token_urlsafe(24)
    marker = "saved-" + secrets.token_hex(12)
    env = {
        **journal_env(url),
        "ORCHMESH_SANDBOX_IMAGE_DIR": str(image_path(Settings())),
        "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
    }

    def respond(user, seen, body):
        if "AUTH_TRIAL" in user:
            return {"content": "trial-ok"}
        if "REAUTHORIZED" in user:
            if "order" not in seen:
                return call("order", "mcp__proof__shipment_receipt", order="after")
            assert receipt in seen["order"]
            return {"content": "verified"}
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
                    url=url,
                    token=secrets.token_urlsafe(24),
                )
                probe(app, server)
                draft = app(
                    "agents",
                    name="恢复验收",
                    instructions="查订单",
                    tools=[],
                    mcps=[{"id": server["id"]}],
                )
                agent = draft["id"]
                trial = app.start_trial(draft, "AUTH_TRIAL")
                app.wait(*trial)
                app.publish(agent, trial[1])
                access = f"agents/{agent}/mcp-access"
                asyncio.run(register(dsn, password))
                with reader(app, password) as user:
                    personal = user(
                        "mcp", name="proof", url=url, token=secrets.token_urlsafe(24)
                    )
                    probe(user, personal)
                    key = personal["id"]
                    user.client.put(
                        f"mcp/{key}/state", json={"id": key, "enabled": True}
                    ).raise_for_status()
                    grant, proof = consent(user, access)
                    chat = user("conversations", agent_id=agent)["id"]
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
                finalize(
                    service_env(data, model, admin, dsn),
                    refused="Stop the OrchMesh service",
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

            shutil.copytree(
                data,
                root / "files",
                ignore=shutil.ignore_patterns("grants", "logs"),
            )
            # Ordinary restart preserves the user's decisions. Revoke only AFTER
            # the offline database and matching file backup have been taken.
            with (
                api(data, model, admin, dsn, overrides=env) as app,
                reader(app, password) as user,
            ):
                assert (
                    user.get(access)["grant_id"] == grant
                    and user.get("mcp")[0]["enabled"]
                )
                user.client.delete(
                    access, params={"grant_id": grant}
                ).raise_for_status()
                assert not user.get(access)["granted"]

        # Restore files to their original absolute path, as recorded by Artifact.
        # OrbStack can retain the old directory after rename. As on a fresh
        # host, recreate this disposable test directory from the offline copy.
        (data / "grants").rmdir()
        shutil.rmtree(data)
        (root / "files").rename(data)
        assert not (data / "grants").exists()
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
            restored = service_env(data, model, admin, dsn)
            finalize(restored, "wrong-target", refused="not the restore target")
            # Even with no live Task or sandbox, a queued workflow could perform
            # external I/O after startup. Exercise the real DBOS client while offline.
            client = DBOSClient(system_database_url=restored["ORCHMESH_DATABASE_URL"])
            try:
                client.enqueue(
                    {
                        "workflow_name": "restore_probe",
                        "workflow_id": "restore-check",
                        "queue_name": "restore-test",
                    }
                )
                finalize(restored, refused="unfinished DBOS workflows")
                client.cancel_workflow("restore-check")
            finally:
                client.destroy()
            saved = db.execute("SELECT grant_id FROM agent_mcp_access").fetchone()
            assert saved and saved["grant_id"] == grant
            finalize(restored)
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
                    "trial-ok",
                    "workspace",
                    "prepare",
                    "deliver",
                    "delivered",
                    "reopen",
                    "recovered",
                ]
                print(
                    "PASS offline restore: account, encrypted MCP, history, download,"
                    " idempotency, new sandbox and checkpoint"
                )
                with reader(app, password) as user:
                    runs = f"conversations/{chat}/runs"
                    request = {"text": "REAUTHORIZED", "request_id": "blocked"}
                    assert user.get("mcp") == [personal] and not personal["enabled"]
                    assert not user.get(access)["granted"]
                    assert user.client.put(access, json=proof).status_code == 409
                    assert (
                        user.client.delete(
                            access, params={"grant_id": grant}
                        ).status_code
                        == 409
                    )
                    assert user.client.post(runs, json=request).status_code == 409
                    probe(user, personal)
                    probe(app, server)
                    assert user.client.post(runs, json=request).status_code == 409
                    assert not effects and not user.tasks(chat)
                    trial = app.start_trial(
                        app.get(f"agents/{agent}"), "AUTH_TRIAL", "new-trial"
                    )
                    app.wait(*trial)
                    app.publish(agent, trial[1])
                    chat = user("conversations", agent_id=agent)["id"]
                    runs = f"conversations/{chat}/runs"
                    before = len(model.actions)
                    assert user.client.post(runs, json=request).status_code == 403
                    assert len(model.actions) == before and not effects
                    new_grant, _ = consent(user, access)
                    assert new_grant != grant
                    user.wait(*user.start("REAUTHORIZED", "new", chat))
                    assert effects == ["after"]
                    print(
                        "PASS post-backup revocation, stale proof denied, "
                        "new consent, one dispatch"
                    )


if __name__ == "__main__":
    with (
        tempfile.TemporaryDirectory() as folder,
        journal(0) as (url, effects, _, receipt),
    ):
        scenario(Path(folder), url, effects, receipt)
