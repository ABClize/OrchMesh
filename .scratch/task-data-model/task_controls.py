"""Check PostgreSQL constraints, controlled races and atomic stop dispatch on a disposable database."""

import asyncio
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version
from pathlib import Path

import psycopg
from dbos import DBOS, DBOSClient
from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database

OWNER = uuid.UUID(int=101)
NEW = """insert into study.task(id, owner_id, conversation_id, root_id, parent_id, request_key)
           values (%s,%s,%s,%s,%s,%s)"""
GUARD = """ where id=%s and owner_id=%s and revision=0 and writer_epoch=0 and outcome is null
             and stop_requested_at is null and started_at is not null and pause_id is null"""
PUBLISH = (
    """update study.task set outcome='succeeded',resolution='{}',
          finished_at=clock_timestamp(), revision=revision+1"""
    + GUARD
)
STOP = (
    """update study.task set stop_requested_at=clock_timestamp(),
       writer_epoch=writer_epoch+1, revision=revision+1"""
    + GUARD
)


def verify_constraints(c):
    def conflict(values, name):
        try:
            c.execute(NEW, values)
        except psycopg.errors.UniqueViolation as exc:
            assert exc.diag.constraint_name == name, exc
        else:
            raise AssertionError("duplicate accepted")

    c.execute(NEW, ("a", OWNER, "c", "a", None, "request"))
    conflict(("b", OWNER, "c", "b", None, "other"), "active_root")
    c.execute("update study.task set admin_hidden_at=clock_timestamp() where id='a'")
    conflict(("b", OWNER, "c", "b", None, "other"), "active_root")
    conflict(("b", OWNER, "another", "b", None, "request"), "root_request")
    c.execute(NEW, ("child", OWNER, "c", "a", "a", "work"))
    conflict(("repeat", OWNER, "c", "a", "child", "work"), "child_work")
    for tid in ("child", "a"):
        c.execute(
            "update study.task set outcome='failed',resolution='{}',finished_at=clock_timestamp() where id=%s",
            (tid,),
        )
    c.execute(NEW, ("b", OWNER, "c", "b", None, "other"))
    c.execute(NEW, ("new", OWNER, "c", "b", "b", "work"))
    c.execute(
        "update study.task set writer_epoch=1,started_at=clock_timestamp() where id='new'"
    )
    assert c.execute(PUBLISH, ("new", OWNER)).rowcount == 0
    try:
        c.execute("update study.task set outcome='succeeded' where id='new'")
    except psycopg.errors.CheckViolation:
        pass
    else:
        raise AssertionError("accepted incomplete terminal data")
    print(
        "constraints: one active root, request and work scopes, stale writer and incomplete outcome checked"
    )


def wait_batches(c):
    # Fixed work set inside one authorized root. Only the test driver writes here.
    c.execute(NEW, ("batch", OWNER, "groups", "batch", None, "groups"))
    for child in ["cost", "supply"]:
        c.execute(NEW, (child, OWNER, "groups", "batch", "batch", child))
    c.execute(
        "update study.task set started_at=clock_timestamp() where root_id='batch'"
    )
    c.execute("update study.task set pause_id='p2' where id='batch'")
    c.execute("""insert into study.pending_action(task_id,pause_id,call_id,kind,wait_mode,depends_on,payload)
                values ('batch','p1','A','wait','any',ARRAY['cost','supply'],'{}'),
                       ('batch','p2','A','wait','any',ARRAY['cost','supply'],'{}'),
                       ('batch','p2','B','wait','all',ARRAY['cost','supply'],'{}'),
                       ('batch','p2','Q','question',null,null,'{"region":["north","south"]}')""")
    c.execute(
        "delete from study.pending_action where task_id='batch' and pause_id='p1' and call_id='A'"
    )

    def settle(changed):
        with c.transaction():
            assert c.execute(
                "select id from study.task where id='batch' and owner_id=%s for update",
                (OWNER,),
            ).fetchone()
            assert c.execute(PUBLISH, (changed, OWNER)).rowcount == 1
            # Only this root, its current pause and open actions; take one snapshot per resolved call.
            changed_rows = c.execute(
                """with ready as (
               select a.task_id,a.pause_id,a.call_id,
                      jsonb_object_agg(d.id,coalesce(d.outcome,'active')) as result
               from study.pending_action a
               join study.task t on t.id=a.task_id and t.pause_id=a.pause_id
               join study.task d on d.id=any(a.depends_on) and d.owner_id=t.owner_id and d.root_id=t.root_id
               where t.owner_id=%s and t.root_id='batch' and t.outcome is null and t.stop_requested_at is null
                 and a.resolved_at is null and a.depends_on @> ARRAY[%s]::text[]
               group by a.task_id,a.pause_id,a.call_id
               having count(*)=cardinality(a.depends_on) and
                  case a.wait_mode when 'any' then bool_or(d.outcome is not null)
                                    else bool_and(d.outcome is not null) end)
               update study.pending_action a set resolution=r.result,resolved_at=clock_timestamp()
               from ready r where (a.task_id,a.pause_id,a.call_id)=(r.task_id,r.pause_id,r.call_id)
               and a.resolved_at is null returning a.call_id""",
                (OWNER, changed),
            ).fetchall()
            return [row["call_id"] for row in changed_rows]

    assert settle("cost") == ["A"]
    assert settle("supply") == ["B"]
    answers = {
        r["call_id"]: r["resolution"]
        for r in c.execute("select * from study.pending_action where task_id='batch'")
    }
    assert answers == {
        "A": {"cost": "succeeded", "supply": "active"},
        "B": {"cost": "succeeded", "supply": "succeeded"},
        "Q": None,
    }
    print(
        "waits: old cleanup isolated; any and all snapshots distinct; question remains open"
    )


def race(dsn, first, second, tid):
    with (
        psycopg.connect(dsn) as a,
        psycopg.connect(dsn) as b,
        psycopg.connect(dsn, autocommit=True) as inspect,
    ):
        inspect.execute(NEW, (tid, OWNER, tid, tid, None, tid))
        inspect.execute(
            "update study.task set started_at=clock_timestamp() where id=%s", (tid,)
        )
        assert a.execute(first, (tid, OWNER)).rowcount == 1
        b.execute("set local lock_timeout='6s'")
        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(b.execute, second, (tid, OWNER))
            try:
                deadline = time.monotonic() + 3
                while (
                    a.info.backend_pid
                    not in inspect.execute(
                        "select pg_blocking_pids(%s)", (b.info.backend_pid,)
                    ).fetchone()[0]
                ):
                    assert not writer.done() and time.monotonic() < deadline
                    time.sleep(0.01)
            finally:
                a.commit()
            assert writer.result().rowcount == 0
        b.commit()
        phase = inspect.execute(
            "select phase from study.task_phase where id=%s", (tid,)
        ).fetchone()[0]
        assert phase == ("cancelling" if first == STOP else "succeeded")
        print(tid, phase, "blocked competitor changed 0 rows")


@DBOS.workflow()
async def echo(value):
    return value


@DBOS.workflow()
async def pending():
    return await DBOS.recv_async(topic="answer", timeout_seconds=60)


@DBOS.workflow()
async def close_task(tid):
    # Only the workflow is stopped here. External work still needs independent confirmation.
    await DBOS.cancel_workflows_async([tid])
    return "requested"


def enqueue(c, name, tid, *args):
    client.enqueue_in_transaction(
        c,
        {"queue_name": "control-tests", "workflow_name": name, "workflow_id": tid},
        *args,
    )


def dispatch(abort):
    with db.connect() as c:
        assert (
            c.execute(
                text("""update study.task set stop_requested_at=clock_timestamp(),
               writer_epoch=writer_epoch+1,revision=revision+1 where id='stop-target'
               and owner_id=:owner and outcome is null and stop_requested_at is null"""),
                {"owner": OWNER},
            ).rowcount
            == 1
        )
        enqueue(c, "close_task", "stop-target/close", "stop-target")
        if abort:
            c.rollback()
        else:
            c.commit()


async def check_dbos(dsn, c):
    global db, client
    db = create_engine(dsn.replace("postgresql://", "postgresql+psycopg://"))
    DBOS(
        config={
            "name": "task-controls",
            "system_database_url": dsn,
            "application_version": "tc1",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    DBOS.launch()
    client = DBOSClient(system_database_url=dsn, application_name="task-controls")
    try:
        async with asyncio.timeout(35):
            await DBOS.register_queue_async("control-tests", polling_interval_sec=0.1)
            for value in ("first", "different"):
                with db.begin() as txn:
                    enqueue(txn, "echo", "fixed-key", value)
                assert await DBOS.get_result_async("fixed-key") == "first"
            print("workflow ID: same ID and different input returned the first result")
            c.execute(
                NEW,
                (
                    "stop-target",
                    OWNER,
                    "stop-thread",
                    "stop-target",
                    None,
                    "stop-target",
                ),
            )
            with db.begin() as txn:
                enqueue(txn, "pending", "stop-target")
            while (
                await DBOS.get_workflow_status_async("stop-target")
            ).status != "PENDING":
                await asyncio.sleep(0.05)

            def phase():
                return c.execute(
                    "select phase from study.task_phase where id='stop-target'"
                ).fetchone()["phase"]

            assert phase() == "accepted"
            c.execute(
                "update study.task set started_at=clock_timestamp() where id='stop-target'"
            )
            assert phase() == "running"
            c.execute("update study.task set pause_id='p1' where id='stop-target'")
            assert phase() == "waiting"
            dispatch(True)
            assert (
                phase() == "waiting"
                and await DBOS.get_workflow_status_async("stop-target/close") is None
            )
            dispatch(False)
            assert await DBOS.get_result_async("stop-target/close") == "requested"
            assert (
                await DBOS.get_workflow_status_async("stop-target")
            ).status == "CANCELLED"
            assert phase() == "cancelling"
            # This target waits only for a message. No sandbox, model or external operation exists.
            assert (
                c.execute(
                    """update study.task set outcome='cancelled',resolution='{}',finished_at=clock_timestamp(),
                        pause_id=null,revision=revision+1 where id='stop-target' and owner_id=%s
                        and outcome is null and stop_requested_at is not null""",
                    (OWNER,),
                ).rowcount
                == 1
            )
            assert phase() == "cancelled"
            print(
                "stop: intent and control enqueue rolled back together; committed cancellation required separate confirmation"
            )
    finally:
        client.destroy()
        await asyncio.to_thread(DBOS.destroy)
        db.dispose()


if __name__ == "__main__":
    print("DBOS", version("dbos"))
    with database() as (box, pw):
        url, connection = connect(box, pw)
        with connection:
            connection.execute(Path(__file__).with_name("schema.sql").read_text())
            verify_constraints(connection)
            wait_batches(connection)
            race(url, STOP, PUBLISH, "stop-first")
            race(url, PUBLISH, STOP, "publish-first")
            asyncio.run(check_dbos(url, connection))
