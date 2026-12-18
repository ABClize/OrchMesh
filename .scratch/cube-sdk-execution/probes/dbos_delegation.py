"""Compare DBOS workflow trees and wait scopes on ephemeral PostgreSQL.

Run this script only via its no-argument entry point. The worker is private.
Does not start OrchMesh, A2A, a model, DSH or a sandbox.
"""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

import psycopg
import sqlalchemy as sa
from dbos import DBOS, DBOSClient, SetWorkflowID

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.insert(0, str(ROOT / "apps/server/src"))
from platform_recovery import connect, database

NAME = "delegation-test"
QUEUE = "delegate"
PEERS = ["early", "late"]


def audit(label):
    with psycopg.connect(os.environ["PROBE_URL"]) as c:
        c.execute("INSERT INTO audit VALUES (%s)", (label,))


@DBOS.workflow()
async def peer():
    return await DBOS.recv_async(topic="finish", timeout_seconds=120)


@DBOS.workflow()
async def tree():
    with SetWorkflowID("native-child"):
        await DBOS.start_workflow_async(peer)
    await DBOS.recv_async(topic="finish", timeout_seconds=120)


async def first(ids):
    handles = [await DBOS.retrieve_workflow_async(uid) for uid in ids]
    winner = await DBOS.wait_first_async(handles, polling_interval_sec=0.1)
    return winner.workflow_id


@DBOS.step()
async def note_winner(label):
    audit(label)


@DBOS.step()
async def combined():
    uid = await first(PEERS)
    audit("combined:" + uid)
    return await DBOS.get_result_async("late")


@DBOS.workflow()
async def join(mode):
    if mode == "step":
        return await combined()
    if mode == "cancel":
        return await first(["independent"])
    uid = await first(PEERS)
    await note_winner("workflow:" + uid)
    return await DBOS.get_result_async("late")


async def worker():
    dsn = os.environ["PROBE_URL"]
    url = dsn.replace("postgresql://", "postgresql+psycopg://")
    DBOS(
        config={
            "name": NAME,
            "application_version": "experiment-v1",
            "system_database_url": url,
            "enable_otlp": False,
        }
    )
    DBOS.launch()
    await DBOS.register_queue_async(QUEUE, polling_interval_sec=0.1)
    client = DBOSClient(system_database_url=url, application_name=NAME)
    try:
        if os.environ["PROBE_STAGE"] == "first":
            engine = sa.create_engine(url)
            with engine.begin() as c:
                for name, uid, *args in [
                    ("peer", "independent"),
                    ("tree", "native-parent"),
                    ("peer", "early"),
                    ("peer", "late"),
                    ("join", "parent", "cancel"),
                    ("join", "combined", "step"),
                    ("join", "split", "workflow"),
                ]:
                    # Store an app-owned parent in the same transaction as admission.
                    parent = "parent" if uid == "independent" else None
                    c.execute(
                        sa.text("INSERT INTO task VALUES (:k, :p)"),
                        {"k": uid, "p": parent},
                    )
                    client.enqueue_in_transaction(
                        c,
                        {
                            "workflow_name": name,
                            "workflow_id": uid,
                            "queue_name": QUEUE,
                        },
                        *args,
                    )
            engine.dispose()
            while True:
                statuses = [
                    await DBOS.get_workflow_status_async(x)
                    for x in ["native-child", "independent", "parent", "early", "late"]
                ]
                if all(s and s.status == "PENDING" for s in statuses):
                    break
                await asyncio.sleep(0.05)
            await DBOS.cancel_workflows_async(
                ["native-parent", "parent"], cancel_children=True
            )
            status = await DBOS.get_workflow_status_async("independent")
            assert status and status.status == "PENDING"
            # Keep this child pending until the temporary database is removed.
            await DBOS.send_async("early", "ready", topic="finish")
        else:
            await DBOS.send_async("late", "finish", topic="finish")
        Path("ready").touch()
        while not Path("stop").exists():
            await asyncio.sleep(0.1)
    finally:
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        client.destroy()


def main():
    print("DBOS", version("dbos"), flush=True)
    with (
        tempfile.TemporaryDirectory(prefix="om-join-") as folder,
        database() as (box, password),
    ):
        dsn, sql = connect(box, password)
        sql.execute("CREATE TABLE task (id text PRIMARY KEY, parent text)")
        sql.execute("CREATE TABLE audit (name text)")
        root = Path(folder)

        def calls():
            return [
                x["name"] for x in sql.execute("SELECT name FROM audit ORDER BY name")
            ]

        def steps():
            return [
                (x["uid"], x["fn"])
                for x in sql.execute(
                    "SELECT workflow_uuid uid,function_name fn FROM dbos.operation_outputs "
                    "WHERE workflow_uuid in ('split','combined') ORDER BY 1, function_id"
                )
            ]

        def results():
            return {
                x["id"]: (x["status"], x["parent_workflow_id"], x["business_parent"])
                for x in sql.execute(
                    "SELECT w.workflow_uuid id,w.status,w.parent_workflow_id,t.parent business_parent "
                    "FROM dbos.workflow_status w LEFT JOIN task t ON t.id=w.workflow_uuid"
                )
            }

        for stage in ["first", "restart"]:
            (root / "ready").unlink(missing_ok=True)
            with (root / f"{stage}.log").open("wb") as f:
                proc = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "worker"],
                    cwd=root,
                    env={
                        "HOME": folder,
                        "PATH": os.environ["PATH"],
                        "PROBE_URL": dsn,
                        "PROBE_STAGE": stage,
                        "DBOS__VMID": "join-worker",
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                    stdout=f,
                    stderr=f,
                )
            try:
                deadline = time.monotonic() + 40
                while True:
                    if proc.poll() is not None or time.monotonic() > deadline:
                        log = (
                            (root / f"{stage}.log").read_text().replace(password, "***")
                        )
                        raise RuntimeError(log[-1800:])
                    if (root / "ready").exists():
                        if (
                            stage == "first"
                            and len(calls()) >= 2
                            and ("split", "note_winner") in steps()
                        ):
                            break
                        if stage == "restart" and all(
                            results()[w][0] == "SUCCESS" for w in ["combined", "split"]
                        ):
                            break
                    time.sleep(0.1)
                print(
                    stage,
                    "calls:",
                    calls(),
                    "checkpoints:",
                    steps(),
                    "states:",
                    results(),
                    flush=True,
                )
                assert results()["native-child"] == ("CANCELLED", "native-parent", None)
                assert results()["independent"] == ("PENDING", None, "parent")
                assert results()["parent"][0] == "CANCELLED"
                if stage == "first":
                    assert calls() == ["combined:early", "workflow:early"]
                    assert ("split", "DBOS.waitFirst") in steps()
                    assert not any(key == "combined" for key, _ in steps())
                    proc.kill()
                else:
                    assert len(calls()) == 3 and calls().count("workflow:early") == 1
                    assert ("split", "DBOS.getResult") in steps()
                    assert ("combined", "combined") in steps()
                    (root / "stop").touch()
                code = proc.wait(timeout=12)
                assert code == (-9 if stage == "first" else 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=8)
        sql.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["worker"]:
        asyncio.run(worker())
    else:
        main()
