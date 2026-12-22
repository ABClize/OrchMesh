"""A stop revokes writers immediately and settles after confirmed resource release."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import admit, configure, start

from orchmesh.platform.coordination import NoLongerActive, authorized
from orchmesh.platform.lifecycle import advance, confirm_stop, finish
from orchmesh.platform.operations import begin_effect, record_evidence
from orchmesh.platform.pauses import Action, pause
from orchmesh.storage import SandboxBinding, Task, now_utc


async def test_unverified_exit_blocks_closure_and_the_next_writer(app):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(service, client)
        token = await start(service, tid)
        begin = service.db.sessions.begin
        async with begin() as session:
            session.add(
                SandboxBinding(
                    task_id=tid, generation=1, creation_key="proof", instance_id="box"
                )
            )
        with pytest.raises(ValueError, match="released"):
            async with begin() as session:
                await finish(session, service, token, "succeeded", {})
        dest = f"/api/conversations/{cid}"
        response = await client.post(dest + "/stop", json={"task_id": tid})
        assert response.json()["status"] == "cancelling"
        with pytest.raises(NoLongerActive):
            async with begin() as session:
                await finish(session, service, token, "failed", {})
        with pytest.raises(ValueError, match="released"):
            async with begin() as session:
                await confirm_stop(session, service, tid)
        assert (await client.post(dest + "/fork")).status_code == 409
        assert (
            await client.post(dest + "/runs", json={"text": "new"})
        ).status_code == 409
        async with begin() as session:
            (await session.get(SandboxBinding, (tid, 1))).released_at = now_utc()
        async with begin() as session:
            await confirm_stop(session, service, tid)
        other = await service.admit(owner, cid, "next", "new")
        assert (await client.post(dest + "/stop", json={"task_id": tid})).json()[
            "status"
        ] == "cancelled"
        async with service.db.sessions() as session:
            assert (await session.get(Task, other)).status == "accepted"


@pytest.mark.parametrize("arrival", ["early", "during", "after"])
async def test_review_and_receipt_race_preserves_one_resolution_and_blocks_resend(
    app, arrival
):
    from pydantic_ai import CallDeferred

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, cid, tid = await admit(service, client)
        token = await start(service, tid)
        args = {"value": 42}
        key = "op"
        tool = "mcp__demo__write"
        result = {"done": True}
        begin = service.db.sessions.begin
        async with begin() as session:
            task = await authorized(session, token)
            assert await begin_effect(session, task, key, tool, args) is None
        async with begin() as session:
            task = await authorized(session, token)
            with pytest.raises(CallDeferred):
                await begin_effect(session, task, key, tool, args)
            blocked = await begin_effect(session, task, "other", tool, {"value": 43})
            assert blocked["result"]["error"] == "PENDING_OPERATION"

        async def deliver():
            return await record_evidence(service, token, key, tool, args, result)

        if arrival == "early":
            assert await deliver() == result
        async with begin() as session:
            pid = await pause(
                session,
                token,
                [Action("write", "review", {"operation_id": key, "tool": tool})],
            )
        dest = f"/api/tasks/{tid}/answers"
        data = {
            "pause_id": pid,
            "call_id": "write",
            "answer": {"kind": "review", "acknowledge": True},
        }
        if arrival == "during":
            assert await deliver() == result
        if arrival == "after":
            [action] = (await client.get(f"/api/conversations/{cid}")).json()[
                "pending_actions"
            ]
            review = action["actions"][0]
            assert (
                review["kind"] == "review"
                and review["tool"] == tool
                and "value" not in str(review)
            )
            for incorrect in (False, 1, "yes"):
                assert (
                    await client.post(
                        dest,
                        json={
                            **data,
                            "answer": {"kind": "review", "acknowledge": incorrect},
                        },
                    )
                ).status_code == 422
            assert (await client.post(dest, json=data)).status_code == 200
            assert (await deliver())["unknown"]
        else:
            assert (await client.post(dest, json=data)).status_code == 409
        async with begin() as session:
            decision = await advance(session, service, tid, pid)
        async with begin() as session:
            task = await authorized(session, decision.token)
            saved = await begin_effect(session, task, key, tool, args)
            assert saved["result"] == decision.results["write"]
            if arrival == "after":
                assert saved["result"]["unknown"]
                duplicate = await begin_effect(session, task, "changed-id", tool, args)
                assert duplicate["result"]["error"] == "UNCONFIRMED_OPERATION"
                assert duplicate["result"]["operation_id"] == key
            else:
                assert saved["result"] == result
        send = service.client.send_bulk_in_transaction
        assert send.call_count == (0 if arrival == "early" else 1)


async def test_failed_resume_closes_only_the_current_batch(
    app,
):
    from test_task_coordination import question, series

    from orchmesh.platform.lifecycle import fail_boundary
    from orchmesh.storage import PendingAction

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        begin = service.db.sessions.begin
        async with begin() as session:
            current = await pause(session, root, [question()])
        with pytest.raises(NoLongerActive):
            async with begin() as session:
                await fail_boundary(
                    session, service, root.task_id, "stale", pid="stale"
                )
        async with begin() as session:
            await fail_boundary(
                session, service, root.task_id, "interrupted", pid=current
            )
        with pytest.raises(NoLongerActive):
            async with begin() as session:
                await fail_boundary(session, service, root.task_id, "outdated", root)
        async with service.db.sessions() as session:
            failed = await session.get(Task, root.task_id)
            assert failed.status == "failed" and failed.error == "interrupted"
            assert (
                await session.get(PendingAction, (root.task_id, current, "ask"))
            ).resolution == {"closed": "failed"}


@pytest.mark.parametrize(
    ("tool", "first", "repeated", "distinct"),
    [
        (
            "run_command",
            {"command": "python3 report.py", "timeout": 1},
            {"command": "python3 report.py", "timeout": 300},
            {"command": "python3 status.py", "timeout": 1},
        ),
        (
            "write",
            {"path": "report.txt", "content": "abc"},
            {"path": "/workspace/report.txt", "content": "abc", "expected_hash": None},
            {"path": "other.txt", "content": "abc"},
        ),
        (
            "edit",
            {"path": "doc/a", "old_text": "a", "new_text": "aa"},
            {
                "path": "./doc/a",
                "old_text": "a",
                "new_text": "aa",
                "expected_hash": "v",
            },
            {"path": "./doc/a", "old_text": "a", "new_text": "ab"},
        ),
        (
            "mcp__jobs__submit",
            {"timeout": 1},
            {"timeout": 1},
            {"timeout": 300},
        ),
    ],
)
async def test_unknown_effect_is_not_retried_by_changing_local_execution_options(
    app, tool, first, repeated, distinct
):
    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(service, client)
        token = await start(service, tid)
        async with service.db.sessions.begin() as session:
            task = await authorized(session, token)
            assert await begin_effect(session, task, "original", tool, first) is None
            pid = await pause(
                session,
                token,
                [Action("call", "review", {"operation_id": "original", "tool": tool})],
            )
        response = await client.post(
            f"/api/tasks/{tid}/answers",
            json={
                "pause_id": pid,
                "call_id": "call",
                "answer": {"kind": "review", "acknowledge": True},
            },
        )
        assert response.is_success
        async with service.db.sessions.begin() as session:
            decision = await advance(session, service, tid, pid)
            task = await authorized(session, decision.token)
            retry = await begin_effect(session, task, "changed-id", tool, repeated)
            assert retry["result"]["error"] == "UNCONFIRMED_OPERATION"
            assert retry["result"]["operation_id"] == "original"
            # The prior call was uncertain. This call definitively did not run.
            assert "unknown" not in retry["result"]
            assert await begin_effect(session, task, "another", tool, distinct) is None
