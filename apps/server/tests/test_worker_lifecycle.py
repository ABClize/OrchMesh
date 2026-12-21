"""The local exit signal must never let cleanup race a still-running tool."""

import asyncio

import pytest


async def test_incompatible_vm_directory_is_rejected_before_bootstrap(
    app, tmp_path, monkeypatch
):
    from orchmesh.platform import boxes, worker

    async def unexpected_bootstrap(session):
        pytest.fail("No work may start against the previous worker's VM directory")

    monkeypatch.setattr(boxes, "_default_home", tmp_path / "previous")
    monkeypatch.setattr(worker, "ensure_builtins", unexpected_bootstrap)
    with pytest.raises(RuntimeError, match="Changing BoxLite home"):
        async with app.router.lifespan_context(app):
            pytest.fail("The worker must refuse the wrong VM directory")


async def test_stop_waits_for_cancelled_model_cleanup_and_frees_capacity(app):
    manager = app.state.manager
    manager.model_slots = asyncio.Semaphore(1)
    running, cleaning, allow_exit = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def run():
        async with manager.model_run("first"):
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaning.set()
                await allow_exit.wait()

    async with asyncio.timeout(3):
        model = asyncio.create_task(run())
        await running.wait()
        model.cancel()
        await cleaning.wait()
        stop = asyncio.create_task(manager.wait_for_exit("first"))
        await asyncio.sleep(0)
        assert not stop.done()
        assert "first" in manager.active_runs
        # An unrelated task with no active model must be free to close.
        await manager.wait_for_exit("other")
        allow_exit.set()
        with pytest.raises(asyncio.CancelledError):
            await model
        await stop
        assert not manager.active_runs
        async with manager.model_run("second"):
            assert "second" in manager.active_runs


async def test_duplicate_run_cannot_replace_the_original_exit_signal(app):
    manager = app.state.manager
    manager.model_slots = asyncio.Semaphore(2)
    async with manager.model_run("same"):
        with pytest.raises(RuntimeError, match="already running"):
            async with manager.model_run("same"):
                pytest.fail("concurrent task execution")
        assert "same" in manager.active_runs
    assert not manager.active_runs
