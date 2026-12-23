"""Measure graph and detail subscriptions with disposable PostgreSQL and DBOS."""

import argparse
import asyncio
import json
import secrets
import tempfile
import threading
from contextlib import asynccontextmanager
from getpass import getpass
from pathlib import Path
from statistics import median
from time import monotonic, sleep, time

import httpx
import psycopg
from harness import api, model_server
from migration import ROOT
from postgres import connect, database, docker
from runtime_recovery import ask, respond, submit

VIEWS = 6
WINDOW = 6


def queries(observer):
    # Monitor via another DB. Count application queries, including background
    # work, but exclude transaction control, connection setup and utility SQL.
    return int(
        observer.execute(
            r"""
            SELECT coalesce(sum(calls), 0) FROM pg_stat_statements
            WHERE dbid = (SELECT oid FROM pg_database WHERE datname='orchmesh')
              AND query ~* '^\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\M'
            """
        ).fetchone()[0]
    )


def report(label, observer, start, initial, delays=()):
    calls = queries(observer) - initial
    elapsed = monotonic() - start
    timing = (
        f", first frame median/max {median(delays):.0f}/{max(delays):.0f} ms"
        if delays
        else ""
    )
    print(f"{label}: {calls} SQL / {elapsed:.3f} s = {calls / elapsed:.1f}/s{timing}")


class Dashboard:
    """One graph and one inspector, retaining the inspector cursor on reconnect."""

    def __init__(self, client, cid, tid):
        self.client, self.cid, self.tid = client, cid, tid
        self.after = -1
        self.last_event_id = None
        self.history = []
        self.frames = {}

    async def stream(self, graph):
        path = f"conversations/{self.cid}/graph" if graph else f"tasks/{self.tid}"
        headers = {}
        if not graph and self.last_event_id is not None:
            headers["Last-Event-ID"] = self.last_event_id
        async with self.client.stream("GET", path + "/events", headers=headers) as r:
            r.raise_for_status()
            event = None
            async for line in r.aiter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                if line.startswith("id:"):
                    self.last_event_id = line[3:].strip()
                    assert self.last_event_id == f"{self.tid}:{self.after}"
                if not line.startswith("data:"):
                    continue
                data = json.loads(line[5:])
                if event == "history":
                    assert data["next_after"] > self.after
                    assert all(e["seq"] > self.after for e in data["events"])
                    self.history.extend(data["events"])
                    self.after = data["next_after"]
                elif event == "done":
                    assert data["after"] == self.after
                    self.frames["done"] = monotonic()
                    return
                else:
                    assert event == ("graph" if graph else "snapshot"), event
                    task = data["calls"][-1] if graph else data
                    assert task["id"] == self.tid
                    key = event, task["status"]
                    if not graph and key not in self.frames:
                        assert len(task["actions"]) == int(task["status"] == "waiting")
                    self.frames.setdefault(key, monotonic())


async def latency(views, status, start):
    async with asyncio.timeout(10):
        while not all(
            (event, status) in view.frames
            for event in ("graph", "snapshot")
            for view in views
        ):
            await asyncio.sleep(0.01)
    return [
        (view.frames[event, status] - start) * 1000
        for event in ("graph", "snapshot")
        for view in views
    ]


@asynccontextmanager
async def dashboards(views):
    async with asyncio.TaskGroup() as group:
        tasks = []
        for view in views:
            view.frames.clear()
            for graph in (True, False):
                tasks.append(group.create_task(view.stream(graph)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()


async def window(label, observer):
    # Keep window edges clear of the first and last one-second polls.
    await asyncio.sleep(0.5)
    initial, start = queries(observer), monotonic()
    await asyncio.sleep(WINDOW)
    report(label, observer, start, initial)


async def measure(app, observer, release):
    async with httpx.AsyncClient(
        base_url=app.client.base_url,
        headers=app.client.headers,
        trust_env=False,
        timeout=30,
    ) as client:
        cid, tid = app.start("BEFORE", "idle")
        app.wait(cid, tid)
        await window("no clients", observer)
        initial, start = queries(observer), monotonic()
        samples = []

        async def poll():
            then = monotonic()
            r = await client.get(f"conversations/{cid}/graph")
            assert r.raise_for_status().json()["calls"][-1]["id"] == tid
            samples.append((monotonic() - then) * 1000)

        for _ in range(WINDOW // 3):
            await asyncio.gather(*(poll() for _ in range(VIEWS)))
            await asyncio.sleep(3)
        report("idle graph GET", observer, start, initial, samples)
        cid, tid = app.start("AFTER", "active")
        app.wait(cid, tid, "running")
        views = [Dashboard(client, cid, tid) for _ in range(VIEWS)]
        async with dashboards(views):
            initial, start = queries(observer), monotonic()
            delays = await latency(views, "running", start)
            report("open", observer, start, initial, delays)
            await window("running", observer)
            start = monotonic()
            release.set()
            delays = await latency(views, "waiting", start)
            print(f"ask median/max {median(delays):.0f}/{max(delays):.0f} ms")
            await window("waiting", observer)
        assert all(v.after >= 0 and v.last_event_id for v in views)
        (question,) = app.wait(cid, tid, "waiting")["actions"]
        async with dashboards(views):
            initial, start = queries(observer), monotonic()
            delays = await latency(views, "waiting", start)
            report("reconnect", observer, start, initial, delays)
            start = monotonic()
            assert await asyncio.to_thread(submit, app, tid, question, "East") == 200
            delays = await latency(views, "succeeded", start)
            print(f"answer median/max {median(delays):.0f}/{max(delays):.0f} ms")
            async with asyncio.timeout(5):
                while not all("done" in v.frames for v in views):
                    await asyncio.sleep(0.01)
        history = app.get(f"tasks/{tid}/history")
        assert not history["has_more"]
        assert all(v.history == history["events"] for v in views)
        assert app.wait(cid, tid)["result"] == "ANSWERED"
        print("PASS resumed with Last-Event-ID, history complete and unique")


def browser(checkout):
    """Act as a second window while a browser watches the conversation."""
    if not (checkout / "apps/web/dist/index.html").is_file():
        raise SystemExit("Build apps/web first.")
    password = getpass("Choose a temporary test password (12+ characters): ")
    if len(password) < 12:
        raise SystemExit("Test password too short.")

    def model(user, seen, body):
        if user == "BEFORE":
            return {"content": "PREPARED"}
        if "resume" not in seen:
            sleep(6)
            print("ASK", round(time() * 1000), flush=True)
            return ask("resume")
        assert "East" in seen["resume"]
        return {"content": "ANSWERED"}

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(model) as fixture,
    ):
        dsn, db = connect(*pg)
        with db, api(Path(folder), fixture, password, dsn, checkout=checkout) as app:
            cid, tid = app.start("BEFORE", "first")
            app.wait(cid, tid)
            app.client.patch(
                f"conversations/{cid}", json={"title": "QA 观察"}
            ).raise_for_status()
            print(app.client.base_url.join("/"), "acceptance@example.com")
            input("Open QA 观察 and 详情, then press Enter to start. ")
            cid, tid = app.start("AFTER", "second", cid)
            print("ACCEPTED", round(time() * 1000), flush=True)
            (question,) = app.wait(cid, tid, "waiting")["actions"]
            input("Reconnect the browser, then press Enter to answer East. ")
            assert submit(app, tid, question, "East") == 200
            print("RECEIVED", round(time() * 1000), flush=True)
            assert app.wait(cid, tid)["result"] == "ANSWERED"
            input("Check for ANSWERED, then press Enter to stop. ")


def run(checkout):
    release = threading.Event()

    def model(user, seen, body):
        if user == "AFTER" and not seen:
            assert release.wait(45)
        return respond(user, seen, body)

    with (
        database(keep_port=True) as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(model) as fixture,
    ):
        _, db = connect(*pg)
        with db:
            db.execute("ALTER SYSTEM SET shared_preload_libraries='pg_stat_statements'")
        docker("restart", pg[0])
        dsn, db = connect(*pg)
        with (
            db,
            psycopg.connect(dsn, dbname="postgres", autocommit=True) as observer,
            api(
                Path(folder), fixture, secrets.token_urlsafe(23), dsn, checkout=checkout
            ) as app,
        ):
            assert observer.info.dbname == "postgres"
            observer.execute("CREATE EXTENSION pg_stat_statements")
            try:
                asyncio.run(measure(app, observer, release))
            finally:
                release.set()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=ROOT)
    parser.add_argument("--browser", action="store_true", help=browser.__doc__)
    args = parser.parse_args()
    (browser if args.browser else run)(args.checkout.resolve())
