"""OR waits can form a cycle with an independent way out."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from test_task_coordination import published, series

from orchmesh.platform.coordination import claim, delegate
from orchmesh.platform.lifecycle import (
    Resume,
    Wait,
    advance,
    confirm_stop,
    finish,
    stop,
)
from orchmesh.platform.pauses import Action, pause


def wait(call, *targets, mode="all"):
    return Action(
        call, "wait", {"task_ids": [t.task_id for t in targets], "mode": mode}
    )


@pytest.mark.parametrize("reverse", [False, True])
async def test_any_with_exit_accepts_both_orders_and_wakes_only_on_actual_exit(
    app, reverse
):
    async with aclosing(await authenticated(app)) as client:
        service, _, a, b, c = await series(app, client, 3)
        begin = service.db.sessions.begin
        waits = [(a, wait("either", b, c, mode="any")), (b, wait("a", a))]
        pauses = {}
        for task, action in reversed(waits) if reverse else waits:
            async with begin() as session:
                pauses[task.task_id] = await pause(session, task, [action])

        async def resume(session, task):
            return await advance(session, service, task.task_id, pauses[task.task_id])

        async with begin() as session:
            assert isinstance(await resume(session, a), Wait)
            assert isinstance(await resume(session, b), Wait)
            await finish(session, service, c, "failed", {"error": "offline"})
        async with begin() as session:
            ready = await resume(session, a)
            assert isinstance(ready, Resume)
            assert [t["status"] for t in ready.results["either"]["tasks"]] == [
                "waiting",
                "failed",
            ]
            assert isinstance(await resume(session, b), Wait)
            await finish(session, service, ready.token, "succeeded", {"summary": "ok"})
        async with begin() as session:
            ready = await resume(session, b)
            assert isinstance(ready, Resume)
            assert ready.results["a"]["tasks"][0]["status"] == "succeeded"


async def test_all_calls_must_progress_but_only_the_invalid_wait_is_rejected(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, a, b, c = await series(app, client, 3)
        begin = service.db.sessions.begin
        async with begin() as session:
            await pause(session, b, [wait("a", a)])
        async with begin() as session:
            pid = await pause(
                session, a, [wait("both", b, c), wait("either", b, c, mode="any")]
            )
        async with begin() as session:
            assert isinstance(await advance(session, service, a.task_id, pid), Wait)
            # Closing the last exit would strand A, B and C.
            blocked = await pause(session, c, [wait("b", b)])
        async with begin() as session:
            ready = await advance(session, service, c.task_id, blocked)
            assert isinstance(ready, Resume)
            assert "循环" in ready.results["b"]["error"]
            await finish(session, service, ready.token, "succeeded", {"summary": "ok"})
        async with begin() as session:
            ready = await advance(session, service, a.task_id, pid)
            assert isinstance(ready, Resume)
            assert "循环" in ready.results["both"]["error"]
            assert ready.results["either"]["tasks"][1]["status"] == "succeeded"


async def test_any_cannot_bypass_scope_or_ancestry_with_a_completed_target(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, a, b = await series(app, client)
        begin = service.db.sessions.begin
        async with begin() as session:
            await finish(session, service, b, "failed", {"error": "offline"})
        async with begin() as session:
            pid = await pause(
                session,
                a,
                [
                    wait("self", a, b, mode="any"),
                    wait("parent", root, b, mode="any"),
                    Action(
                        "other", "wait", {"task_ids": [b.task_id, "x"], "mode": "any"}
                    ),
                    wait("valid", b, mode="any"),
                ],
            )
        async with begin() as session:
            ready = await advance(session, service, a.task_id, pid)
            assert isinstance(ready, Resume)
            for call in ("self", "parent", "other"):
                assert "error" in ready.results[call]
            assert ready.results["valid"]["tasks"][0]["status"] == "failed"


async def test_cancelling_target_drops_old_wait_but_completes_after_exit(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, a, b = await series(app, client)
        begin = service.db.sessions.begin
        async with begin() as session:
            await pause(session, b, [wait("a", a)])
        await stop(service, b.owner, b.conversation_id, b.task_id)
        async with begin() as session:
            pid = await pause(session, a, [wait("b", b)])
        async with begin() as session:
            assert isinstance(await advance(session, service, a.task_id, pid), Wait)
            await confirm_stop(session, service, b.task_id)
        async with begin() as session:
            ready = await advance(session, service, a.task_id, pid)
            assert isinstance(ready, Resume)
            assert ready.results["b"]["tasks"][0]["status"] == "cancelled"


async def test_child_cannot_wait_indirectly_on_its_creators_implicit_join(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, a, b = await series(app, client)
        agent = await published(service, a.owner, "库存助手")
        work = await delegate(service, b, "new", agent, "查库存", delivery="report")
        begin = service.db.sessions.begin
        async with begin() as session:
            child = await claim(session, work["task_id"])
            await pause(session, a, [wait("b", b)])
        # B cannot finish before its child, even though B has not paused yet.
        async with begin() as session:
            pid = await pause(session, child, [wait("a", a)])
        async with begin() as session:
            blocked = await advance(session, service, child.task_id, pid)
            assert isinstance(blocked, Resume)
            assert "循环" in blocked.results["a"]["error"]
