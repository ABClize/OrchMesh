"""Check concurrent preference writes with disposable PostgreSQL and a local model."""

import secrets
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from harness import api, call, model_server
from postgres import connect, database

ENTRY = "固定使用简洁中文回答"


def main() -> None:
    writers = 4
    ready = Barrier(writers, timeout=20)

    def scenario(user: str, seen: dict, body: dict) -> dict:
        if "save" not in seen:
            ready.wait()
            return call("save", "remember_preference", content=f" {ENTRY} ")
        return {"content": "OK"}

    with (
        database() as pg,
        model_server(scenario) as model,
        tempfile.TemporaryDirectory() as folder,
    ):
        dsn, db = connect(*pg)
        with (
            db,
            api(
                Path(folder),
                model,
                secrets.token_urlsafe(24),
                dsn,
                overrides={"ORCHMESH_MAX_ACTIVE_RUNS": str(writers)},
            ) as app,
            ThreadPoolExecutor(max_workers=8) as pool,
        ):

            def save(index: int) -> str:
                cid, tid = app.start(
                    f"Acceptance preference write {index}", f"preference-{index}"
                )
                assert app.wait(cid, tid)["result"] == "OK"
                return tid

            tasks = set(pool.map(save, range(writers)))
            (entry,) = app.get("context/memory")
            assert entry["content"] == ENTRY
            receipts = db.execute(
                "SELECT task_id, receipt FROM task_operation "
                "WHERE tool = 'remember_preference'"
            ).fetchall()
            assert len(receipts) == len(tasks) == writers
            assert {row["task_id"] for row in receipts} == tasks
            assert {row["receipt"]["result"]["memory_id"] for row in receipts} == {
                entry["id"]
            }
            print("PASS concurrent tools share one preference with separate receipts")

            def add(_: int) -> str:
                return app("context/memory", content="管理页并发写入")["id"]

            assert len(set(pool.map(add, range(8)))) == 1
            assert len(app.get("context/memory")) == 2

            def disable(_: int) -> None:
                app.client.put(
                    "memory-settings", json={"enabled": False}
                ).raise_for_status()

            list(pool.map(disable, range(8)))
            assert app.get("memory-settings") == {"enabled": False}
            print("PASS concurrent manual saves and first-time switch updates")


if __name__ == "__main__":
    main()
