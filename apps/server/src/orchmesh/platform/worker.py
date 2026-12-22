"""One DBOS registration and one set of local resources per FastAPI lifespan."""

import asyncio
import fcntl
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from functools import partial
from threading import Lock

from dbos import DBOS, AsyncSQLAlchemyDatasource, DBOSClient

from ..bootstrap import bootstrap
from ..config import Settings
from ..logging import application_logging
from ..models import http_client
from . import durable, history
from .builtin_skills import ensure_builtins
from .dispatch import APPLICATION, QUEUE, VERSION
from .tasks import Tasks

_owner = Lock()


@contextmanager
def runtime_lock(settings: Settings) -> Iterator[None]:
    # DBOS is process-wide even when applications use different data directories.
    # A rejected launch must never enter another application's shutdown path.
    if not _owner.acquire(blocking=False):
        raise RuntimeError("A worker already owns this process")
    try:
        with (settings.data_dir / "runtime.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
    finally:
        _owner.release()


@asynccontextmanager
async def _dbos(app: Tasks) -> AsyncIterator[None]:
    loop = asyncio.get_running_loop()
    # DBOS 3.9 installs its own asyncio default executor on async calls. Keep
    # the caller's pool alive for teardown and subsequent lifespans. asyncio
    # exposes a setter only. uvloop may not expose its current executor.
    previous = getattr(loop, "_default_executor", None)
    url = app.settings.database_url
    try:
        ds = await AsyncSQLAlchemyDatasource.create(url, engine=app.db.engine)
        DBOS(
            config={
                "name": APPLICATION,
                "system_database_url": url,
                "application_version": VERSION,
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        async with durable.workflows(app, ds):
            # Launch on the serving loop, with all callbacks and clients ready.
            DBOS.launch()
            await DBOS.register_queue_async(QUEUE, polling_interval_sec=0.2)
            yield
    finally:
        pool = previous or ThreadPoolExecutor(thread_name_prefix="asyncio")
        loop.set_default_executor(pool)
        shutdown = loop.run_in_executor(
            pool, partial(DBOS.destroy, destroy_registry=True)
        )
        try:
            await asyncio.shield(shutdown)
        except asyncio.CancelledError:
            # A thread cannot be cancelled. Keep process ownership until it exits.
            await shutdown
            raise


@asynccontextmanager
async def worker(app: Tasks) -> AsyncIterator[None]:
    settings = app.settings
    with runtime_lock(settings), application_logging(settings):
        async with AsyncExitStack() as resources:
            resources.push_async_callback(app.db.engine.dispose)
            # Reject an incompatible SDK default before recovering or admitting work.
            app.sandboxes.boxes.check_home()
            async with app.db.sessions.begin() as session:
                await ensure_builtins(session)
            await bootstrap(app.db, settings)
            await history.initialize(app.db)

            resources.push_async_callback(app.sandboxes.boxes.shutdown)
            app.http = await resources.enter_async_context(http_client(settings))
            resources.callback(setattr, app, "http", None)
            # Admissions use the caller's transaction. DBOS.launch creates
            # the system schema before any recovered workflow can dispatch.
            app.client = DBOSClient(
                system_database_url=settings.database_url,
                application_name=APPLICATION,
                # Only diagnostic reads use the client's own connections. Writes
                # use our open transaction and DBOS runs its own recovery loop.
                retry_connection_errors=False,
                lazy=True,
            )
            resources.callback(app.client.destroy)
            resources.callback(setattr, app, "client", None)
            async with _dbos(app):
                yield
