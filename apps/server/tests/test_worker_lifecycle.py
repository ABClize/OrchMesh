"""The local exit signal must never let cleanup race a still-running tool."""

import asyncio
from types import SimpleNamespace

import pytest


async def test_changed_sandbox_directory_is_rejected_before_bootstrap(
    app, tmp_path, monkeypatch
):
    from orchmesh.platform import worker

    async def unexpected_bootstrap(session):
        pytest.fail("No work may start against the previous worker's VM directory")

    monkeypatch.setattr(
        app.state.manager.sandboxes.boxes, "data", tmp_path / "previous"
    )
    monkeypatch.setattr(worker, "ensure_builtins", unexpected_bootstrap)
    with pytest.raises(RuntimeError, match="Sandbox data directory changed"):
        async with app.router.lifespan_context(app):
            pytest.fail("The worker must refuse the wrong VM directory")


async def test_shutdown_waits_for_all_pauses_and_reports_failures(app, monkeypatch):
    boxes = app.state.manager.sandboxes.boxes
    for name in ("missing", "running", "changed"):
        boxes.handles[name] = SimpleNamespace(process={"id": name})
    finished = []

    async def pause(action, name, *, process):
        assert action == "pause" and process == {"id": name}
        if name == "missing":
            raise ValueError(name)
        # The first failure reaches the supervisor while these RPCs are pending.
        await asyncio.sleep(0)
        finished.append(name)
        if name == "changed":
            raise RuntimeError(name)
        return {}

    async def close():
        finished.append("closed")

    monkeypatch.setattr(boxes.runner, "call", pause)
    monkeypatch.setattr(boxes.runner, "close", close)
    with pytest.raises(ExceptionGroup) as errors:
        await boxes.shutdown()
    assert sorted(finished[:-1]) == ["changed", "running"]
    assert finished[-1] == "closed"
    assert not boxes.handles
    assert {str(e) for e in errors.value.exceptions} == {"missing", "changed"}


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


async def test_workflow_tool_does_not_occupy_a_model_slot_but_must_exit_before_stop(
    app,
):
    manager = app.state.manager
    manager.model_slots = asyncio.Semaphore(1)
    async with manager.tool_run("workflow"):
        async with asyncio.timeout(1), manager.model_run("chat"):
            assert set(manager.active_runs) == {"chat", "workflow"}
        waiter = asyncio.create_task(manager.wait_for_exit("workflow"))
        await asyncio.sleep(0)
        assert not waiter.done()
    await asyncio.wait_for(waiter, 1)
    assert not manager.active_runs
