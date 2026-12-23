"""Only the creator owns stop. Waiting never grants access to another tree."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from test_task_coordination import series
from toolkit import invoke

from orchmesh.platform.coordination import delegate, reuse, task_result, task_statuses
from orchmesh.platform.lifecycle import Wait, advance, confirm_stop, finish
from orchmesh.platform.pauses import Action, pause
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Artifact, Delegation, Task


async def test_assignment_requires_an_explicit_delivery_before_admission():
    task = {"agent_id": "helper", "task": "Verify price"}
    for args in ({}, {"delivery": None}, {"delivery": "text"}):
        with pytest.raises(ValidationError) as exc:
            await invoke(None, None, "start_agent_task", {**task, **args})
        assert exc.value.errors()[0]["loc"] == ("delivery",)


async def test_reuse_accepts_only_the_existing_task_id():
    for field, change in (
        ("task", "modify"),
        ("share_as", "公开"),
        ("delivery", "original"),
    ):
        with pytest.raises(ValidationError) as exc:
            await invoke(
                None, None, "reuse_agent_task", {"task_id": "id", field: change}
            )
        assert exc.value.errors()[0]["loc"] == (field,)


async def test_result_requires_explicit_owned_terminal_read(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        before = await task_result(service, root, child.task_id)
        assert before["status"] == "running" and "result" not in before
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                child,
                "succeeded",
                {"summary": "final", "private": "hidden"},
            )
        assert "final" not in str(await task_statuses(service, root))
        after = await task_result(service, root, child.task_id)
        assert before["delivery"] == after["delivery"] == "report"
        assert after["result"] == "final" and "hidden" not in str(after)
        assert not ({"prompt", "messages", "model", "inputs"} & after.keys())
        new_cid = (await client.post("/api/conversations")).json()["id"]
        foreign = await service.admit(root.owner, new_cid, "Separate", "other")
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, root, foreign)
        async with service.db.sessions.begin() as session:
            p = await pause(
                session,
                root,
                [
                    Action(
                        "read",
                        "wait",
                        {"task_ids": [child.task_id, foreign], "mode": "any"},
                    )
                ],
            )
        async with service.db.sessions.begin() as session:
            results = (await advance(session, service, root.task_id, p)).results
            assert set(results["read"]) == {"error"}


async def test_result_preview_and_authorized_pages_preserve_the_original_answer(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        answer = "开头" + "🧾" * 1200 + "报价 847 元" + "证" * 1800 + "结论"
        async with service.db.sessions.begin() as session:
            await finish(session, service, left, "succeeded", {"summary": answer})

        async def read(caller, **page):
            return await invoke(
                service, caller, "get_task_result", {"task_id": left.task_id, **page}
            )

        first = await read(root)
        assert first["preview"] and first["result_chars"] == len(answer)
        assert len(first["result"]) <= 1400
        assert first["result"].startswith("开头") and first["result"].endswith("结论")
        assert "报价" not in first["result"]
        missing = first["next_offset"]
        tail = first["tail_offset"]
        assert first["result"].startswith(answer[:missing])
        assert first["result"].endswith(answer[tail:])
        collection = select(Delegation.collected_at).where(
            Delegation.target_id == left.task_id
        )
        async with service.db.sessions() as session:
            collected = await session.scalar(collection)
            assert collected is not None

        page = await read(root, offset=missing, limit=600)
        assert page["result"] == answer[missing : missing + 600]
        assert "报价 847 元" in page["result"]
        assert page["offset"] == missing and page["next_offset"] == missing + 600
        assert await read(root, offset=missing, limit=600) == page
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await read(right, offset=missing, limit=600)
        rest = await read(root, offset=page["next_offset"], limit=4096)
        assert rest["next_offset"] is None
        assert answer[:missing] + page["result"] + rest["result"] == answer
        async with service.db.sessions() as session:
            stored = await session.get(Task, left.task_id)
            assert stored.resolution["summary"] == answer
            assert await session.scalar(collection) == collected


async def test_result_files_are_ordered_paged_and_protected_on_every_read(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client, share_as="价格附件")
        async with service.db.sessions.begin() as session:
            await finish(session, service, left, "succeeded", {"summary": "ok"})
            for index in reversed(range(7)):
                session.add(
                    Artifact(
                        id=f"file-{index}",
                        owner_id=root.owner,
                        conversation_id=root.conversation_id,
                        task_id=left.task_id,
                        name=f"{index}.txt",
                        size=1,
                        path="private",
                        digest="a" * 64,
                    )
                )

        async def read(caller, **page):
            return await invoke(
                service, caller, "get_task_result", {"task_id": left.task_id, **page}
            )

        first = await read(root)
        assert first["result"] == "ok" and "preview" not in first
        assert len(first["artifacts"]) == first["next_file_offset"] == 5
        second = await read(root, file_offset=first["next_file_offset"], file_limit=1)
        assert len(second["artifacts"]) == 1 and second["next_file_offset"] == 6
        assert await read(root, file_offset=5, file_limit=1) == second
        last = await read(root, file_offset=second["next_file_offset"])
        assert last["next_file_offset"] is None
        files = first["artifacts"] + second["artifacts"] + last["artifacts"]
        assert [f["id"] for f in files] == [f"file-{i}" for i in range(7)]
        assert files[-1]["input_path"] == "/inputs/file-6/6.txt"
        assert "private" not in str(files)
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await read(right, file_offset=5)
        grant = await reuse(service, right, "reuse", left.task_id)
        assert grant["reused"] and grant["task_id"] == left.task_id
        shared = await read(right, file_offset=5)
        assert len(shared["artifacts"]) == 2
        assert all("input_path" not in row for row in shared["artifacts"])


async def test_result_tool_rejects_invalid_pages_before_collection():
    for page in (
        {"offset": -1},
        {"offset": "1"},
        {"limit": 0},
        {"limit": 4097},
        {"file_offset": False},
        {"file_offset": -1},
        {"file_limit": 0},
        {"file_limit": 21},
    ):
        with pytest.raises(ValidationError):
            await invoke(None, None, "get_task_result", {"task_id": "child", **page})


async def test_parent_terminal_publication_waits_for_all_owned_children(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        begin = service.db.sessions.begin
        async with begin() as session:
            joined = await finish(
                session, service, root, "succeeded", {"summary": "finished"}
            )
        async with begin() as session:
            assert (await session.get(Task, root.task_id)).resolution is None
            await finish(session, service, left, "succeeded", {"summary": "partial"})
        async with begin() as session:
            assert isinstance(
                await advance(session, service, root.task_id, joined), Wait
            )
            await finish(session, service, right, "failed", {"error": "failed"})
        service.client.send_bulk_in_transaction.assert_called_once()
        async with begin() as session:
            assert await advance(session, service, root.task_id, joined) is None
            task = await session.get(Task, root.task_id)
            assert (
                task.status == "succeeded" and task.resolution["summary"] == "finished"
            )


async def test_parent_failure_stops_active_descendants_and_publishes_original_failure(
    app,
):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        begin = service.db.sessions.begin
        async with begin() as session:
            pid = await finish(session, service, root, "failed", {"error": "provider"})
        async with begin() as session:
            assert (await session.get(Task, child.task_id)).status == "cancelling"
            assert (await session.get(Task, root.task_id)).status == "waiting"
            await confirm_stop(session, service, child.task_id)
        async with begin() as session:
            await advance(session, service, root.task_id, pid)
            row = await session.get(Task, root.task_id)
            assert row.status == "failed" and row.error == "provider"


async def test_retry_is_explicit_and_limited_to_failed_work_of_caller(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        agent = (await task_result(service, root, left.task_id))["agent_id"]

        async def redo(token):
            return await delegate(
                service,
                token,
                "retry",
                agent,
                "补齐报价",
                delivery="report",
                retry_of=left.task_id,
            )

        with pytest.raises(HTTPException):
            await redo(root)
        async with service.db.sessions.begin() as session:
            await finish(session, service, left, "failed", {"error": "gone"})
        failure = await task_result(
            service, root, left.task_id, offset=0, file_offset=1
        )
        assert failure["error"] == "gone" and failure["result"] is None
        assert failure["artifacts"] == []
        async with service.db.sessions() as session:
            uncollected = await session.scalar(
                select(Delegation).where(Delegation.target_id == left.task_id)
            )
            assert uncollected.collected_at is None
        with pytest.raises(HTTPException):
            await redo(right)
        new = await redo(root)
        assert new["task_id"] != left.task_id and await redo(root) == new
        async with service.db.sessions() as session:
            assert (
                await session.get(Task, new["task_id"])
            ).inputs.retry_of == left.task_id


async def test_only_callers_can_collect_or_forward_a_delivery(app):
    import hashlib

    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client, share_as="报价清单")
        agent = (await task_result(service, root, left.task_id))["agent_id"]
        path = service.settings.data_dir / "result.txt"
        path.write_bytes(b"one")
        async with service.db.sessions.begin() as session:
            await finish(
                session, service, left, "succeeded", {"summary": "private result"}
            )
            session.add(
                Artifact(
                    id="delivery",
                    owner_id=root.owner,
                    conversation_id=root.conversation_id,
                    task_id=left.task_id,
                    name="result.txt",
                    path=str(path),
                    size=3,
                    digest=hashlib.sha256(b"one").hexdigest(),
                )
            )

        async def forward(caller):
            return await delegate(
                service,
                caller,
                "forward",
                agent,
                "audit",
                share_as="清单复核",
                delivery="report",
                input_ids=["delivery"],
            )

        # Waiting on the same root, knowing the id and having collaboration rights
        # do not confer access. Even the author must first collect the result.
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, right, left.task_id)
        with pytest.raises(HTTPException):
            await forward(right)
        with pytest.raises(HTTPException):
            await forward(root)
        collected = await task_result(service, root, left.task_id)
        assert collected["artifacts"][0]["input_path"] == "/inputs/delivery/result.txt"
        assert await task_result(service, root, left.task_id) == collected
        saved = await forward(root)
        # A second caller must have its own grant, even on an identical reuse.
        with pytest.raises(HTTPException):
            await forward(right)
        with pytest.raises(HTTPException):
            await reuse(service, right, "missing-input", saved["task_id"])
        consent = await reuse(service, right, "reuse", left.task_id)
        assert consent["reused"] and consent["task_id"] == left.task_id
        with pytest.raises(HTTPException):
            await forward(right)
        assert (await task_result(service, right, left.task_id))[
            "result"
        ] == "private result"
        assert (await forward(right))["task_id"] == saved["task_id"]
        async with service.db.sessions.begin() as session:
            (await session.get(Artifact, "delivery")).digest = "changed"
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, right, saved["task_id"])
        assert "清单复核" not in str(await task_statuses(service, right))


@pytest.mark.parametrize("acknowledged", [True, False])
async def test_a_new_assignment_cannot_silently_retry_an_unknown_result(
    app, acknowledged
):
    from orchmesh.platform.operations import begin_effect
    from orchmesh.storage import Operation, now_utc

    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1, delivery="original")
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, child.task_id)
            agent = task.agent_id
            await begin_effect(
                session, task, "ticket", "mcp__package__send", {"id": 21}
            )
            if acknowledged:
                await session.flush()
                op = await session.get(Operation, (task.id, "ticket"))
                op.acknowledged_at = now_utc()
            await finish(session, service, child, "failed", {"error": "disconnected"})
        receipt = await task_result(service, root, child.task_id)
        assert receipt["unconfirmed_operations"] is True
        assert "核实" in receipt["warning"]
        assert "mcp__package__send" not in str(receipt)
        for text, retry, delivery in (
            ("查价格 0", None, "original"),
            ("查价格 0", None, "structured"),
            ("Retry the job", child.task_id, "report"),
        ):
            with pytest.raises(HTTPException) as exc:
                await delegate(
                    service,
                    root,
                    "again",
                    agent,
                    text,
                    delivery=delivery,
                    result_schema={"type": "array", "items": {"type": "integer"}}
                    if delivery == "structured"
                    else None,
                    retry_of=retry,
                )
            assert exc.value.status_code == 409
            assert "核实" in exc.value.detail
        # Reviewing other work is still legitimate.
        assert await delegate(
            service,
            root,
            "independent",
            agent,
            "核对其他凭证",
            delivery="report",
        )


async def test_remote_guard_is_scoped_to_the_same_connection_and_arguments(app):
    from orchmesh.platform.operations import begin_effect, record_evidence

    async with aclosing(await authenticated(app)) as client:
        service, _, left, right = await series(app, client)
        tool, args = "mcp__journal__post", {"order": "42"}

        async def submit(token, grant, key, data, *, alias="journal"):
            tool = f"mcp__{alias}__post"
            async with service.db.sessions.begin() as session:
                actor = await session.get(Task, token.task_id)
                actor.inputs.execution_spec = {
                    **actor.inputs.execution_spec,
                    "mcps": [{"id": grant, "name": alias}],
                }
                return await begin_effect(
                    session, actor, key, tool, data, remote="post"
                )

        assert await submit(left, "first", "original", args) is None
        denied = await submit(right, "first", "copy", args)
        assert denied["result"]["error"] == "UNCONFIRMED_OPERATION"
        renamed = await submit(right, "first", "renamed", args, alias="renamed")
        assert renamed == denied
        assert await submit(right, "second", "other", args) is None
        await record_evidence(service, right, "other", tool, args, {"done": True})
        other = {"order": "43"}
        assert await submit(right, "first", "independent", other) is None
        await record_evidence(
            service, right, "independent", tool, other, {"done": True}
        )
        await record_evidence(service, left, "original", tool, args, {"done": True})
        assert await submit(right, "first", "later", args) is None
