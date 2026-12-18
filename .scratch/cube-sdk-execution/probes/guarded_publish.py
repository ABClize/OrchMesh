"""Design experiment only. Two PostgreSQL clients, synthetic state, private temp files.

Run from this checkout with apps/server/.venv/bin/python. The only Docker
workload is the disposable PostgreSQL database from the acceptance helper.
"""

import os
import shutil
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
from platform_recovery import connect, database

# One synthetic owner, conversation and root task. No user data.
SCHEMA = """
CREATE TABLE conversation(id int PRIMARY KEY, head text NOT NULL);
CREATE TABLE task(id int PRIMARY KEY, phase text NOT NULL, epoch int NOT NULL,
                  generation int NOT NULL, stop_requested boolean NOT NULL,
                  published text);
CREATE TABLE receipt(call_id text PRIMARY KEY, fingerprint text NOT NULL, result text);
CREATE TABLE artifact(version text PRIMARY KEY);
"""
PUBLISH = "publish"
STOP = "stop"
CLAIM = "reserve"


def reset(db):
    db.execute("TRUNCATE task,conversation,receipt,artifact")
    db.execute("INSERT INTO conversation VALUES (1, 'V0')")
    db.execute("INSERT INTO task VALUES (1, 'running', 3, 1, false, NULL)")


def lock_and_change(
    db,
    action,
    *,
    epoch=3,
    generation=1,
    lose_power=False,
    call_id="call-A",
    fingerprint="plot",
):
    # Caller owns transaction. All mutators must use this same lock order.
    db.execute("SELECT * FROM conversation WHERE id=1 FOR UPDATE")
    t = db.execute("SELECT * FROM task WHERE id=1 FOR UPDATE").fetchone()
    if t["phase"] != "running" or t["stop_requested"]:
        return "closed"
    if action == STOP:
        db.execute("UPDATE task SET stop_requested=true,epoch=epoch+1 WHERE id=1")
        return "stopping"
    if (t["epoch"], t["generation"]) != (epoch, generation):
        return "stale"
    if action == CLAIM:
        prior = db.execute(
            "SELECT * FROM receipt WHERE call_id=%s", (call_id,)
        ).fetchone()
        if prior:
            if prior["fingerprint"] != fingerprint:
                return "conflict"
            return "reuse" if prior["result"] is not None else "uncertain"
    if db.execute("SELECT 1 FROM receipt WHERE result IS NULL").fetchone():
        return "uncertain"
    if action == CLAIM:
        db.execute("INSERT INTO receipt VALUES (%s,%s,NULL)", (call_id, fingerprint))
        return "reserved"
    assert action == PUBLISH
    head = db.execute(
        "UPDATE conversation SET head='V1' WHERE id=1 AND head='V0' RETURNING head"
    ).fetchone()
    if not head:
        return "conflict"
    if lose_power:
        raise InterruptedError("injected rollback")
    db.execute("INSERT INTO artifact VALUES ('V1')")
    db.execute("UPDATE task SET phase='completed',published='V1' WHERE id=1")
    return "completed"


def read(db):
    row = db.execute(
        """SELECT head, phase, stop_requested, published,
                  (SELECT count(*) FROM artifact) AS n
           FROM task CROSS JOIN conversation"""
    ).fetchone()
    return tuple(row.values())


def change(db, *args, **kwargs):
    with db.transaction():
        return lock_and_change(db, *args, **kwargs)


def compete(db, other, first, second):
    reset(db)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.transaction():
            win = lock_and_change(db, first)
            loser = pool.submit(change, other, second)
            limit = time.monotonic() + 4
            while time.monotonic() < limit:
                blocked = db.execute(
                    "SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s)) AS ok",
                    (other.info.backend_pid,),
                ).fetchone()["ok"]
                if blocked:
                    break
                time.sleep(0.01)
            else:
                raise AssertionError("No concurrent waiter observed")
        outcome = win, loser.result(timeout=5)
    return outcome, read(db)


def file_demo():
    # A known, quiescent point in a synthetic file. No guest, no snapshot claim.
    with tempfile.TemporaryDirectory(prefix="om-draft-") as tmp:
        path = Path(tmp)
        old, saved, new = (path / name for name in ("A", "V1", "B"))
        old.write_bytes(b"confirmed")
        with old.open("ab") as writer:
            os.fsync(writer.fileno())
            shutil.copyfile(old, saved)
            shutil.copyfile(saved, new)
            assert len({p.stat().st_ino for p in (old, saved, new)}) == 3
            writer.write(b"+late")
            writer.flush()
            assert old.read_bytes() == b"confirmed+late"
            assert saved.read_bytes() == new.read_bytes() == b"confirmed"
        print("late write to A: A changed, V1 and B unchanged")


def main():
    file_demo()
    with database() as (box, password):
        dsn, db = connect(box, password)
        with db, psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as other:
            db.execute(SCHEMA)
            initial = ("V0", "running", False, None, 0)
            success = ("V1", "completed", False, "V1", 1)
            stopping = ("V0", "running", True, None, 0)
            for first, second, result in [
                (STOP, PUBLISH, (("stopping", "closed"), stopping)),
                (PUBLISH, STOP, (("completed", "closed"), success)),
                (PUBLISH, PUBLISH, (("completed", "closed"), success)),
                (STOP, CLAIM, (("stopping", "closed"), stopping)),
                (CLAIM, STOP, (("reserved", "stopping"), stopping)),
                (CLAIM, CLAIM, (("reserved", "uncertain"), initial)),
            ]:
                for _ in range(10):
                    actual = compete(db, other, first, second)
                    assert actual == result, actual
                    n = db.execute("SELECT count(*) AS n FROM receipt").fetchone()["n"]
                    assert n == int(first == CLAIM)
                print(first, "then", second, "10/10 with blocked competitor", actual)
            reset(db)
            assert change(db, PUBLISH, epoch=2) == "stale"
            assert change(db, PUBLISH, generation=0) == "stale"
            assert change(db, CLAIM) == "reserved"
            assert change(other, CLAIM, call_id="new-id") == "uncertain"
            assert change(other, CLAIM, fingerprint="delete") == "conflict"
            assert change(db, PUBLISH) == "uncertain"
            assert read(db) == initial
            print("old worker, old VM and missing receipt rejected")
            db.execute("UPDATE receipt SET result='confirmed'")
            assert change(other, CLAIM) == "reuse"
            print(
                "replacement call ID blocked, mismatched intent rejected, saved receipt reused"
            )
            db.execute("UPDATE conversation SET head='V2'")
            assert change(db, PUBLISH) == "conflict"
            assert read(db) == ("V2", *initial[1:])
            print("base version conflict retains V2")
            reset(db)
            try:
                change(db, PUBLISH, lose_power=True)
            except InterruptedError:
                pass
            assert read(other) == initial
            assert change(other, PUBLISH) == "completed"
            assert read(db) == success
            print(
                "rollback between head and task updates leaves V0; retry publishes once"
            )


if __name__ == "__main__":
    main()
