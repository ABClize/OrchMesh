"""Owner-visible behaviour of the task service, without a live worker."""

from contextlib import aclosing
from unittest.mock import Mock

from conftest import authenticated

from orchmesh.config import ModelProfile


def configure(app):
    manager = app.state.manager
    manager.client = Mock()
    manager.settings.models = [
        ModelProfile(
            key="unit",
            name="Unit",
            id="unit",
            base_url="https://example.invalid/v1",
            api_key="unit",
        )
    ]
    return manager


async def test_same_request_keeps_first_task_and_cannot_replace_its_input(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        data = {"text": "报价", "request_id": "same", "quote": "华东"}
        first = await client.post(url, json=data)
        assert first.status_code == 202, first.text
        assert (await client.post(url, json=data)).json() == first.json()
        changed = {**data, "quote": "西北"}
        assert (await client.post(url, json=changed)).status_code == 409
        other = {**data, "request_id": "other"}
        assert (await client.post(url, json=other)).status_code == 409
        tasks = (await client.get(f"/api/conversations/{cid}/tasks")).json()
        assert [(t["id"], t["status"]) for t in tasks] == [
            (first.json()["id"], "accepted")
        ]
        manager.client.enqueue_in_transaction.assert_called_once()


async def start(engine, owner, cid, key="main", *, prompt="报价"):
    from orchmesh.platform.coordination import claim

    tid = await engine.admit(owner, cid, prompt, key)
    async with engine.db.sessions.begin() as session:
        return await claim(session, tid)


async def published(
    engine, owner, name="价格助手", *, execution=False, shareable=False
):
    import uuid

    from orchmesh.storage import AgentDefinition, AgentVersion

    agent_id = str(uuid.uuid4())
    vid = str(uuid.uuid4())
    definition = {
        "name": name,
        "instructions": "只提供报价",
        "shareable": shareable,
        "tools": ["collaboration", "execution"] if execution else ["collaboration"],
    }
    async with engine.db.sessions.begin() as session:
        session.add(
            AgentDefinition(
                id=agent_id, owner_id=owner, draft=definition, published_version=vid
            )
        )
        session.add(AgentVersion(id=vid, agent_id=agent_id, definition=definition))
    return agent_id


async def test_two_branches_share_one_assignment_and_cannot_change_the_request(app):
    import uuid

    import pytest
    from fastapi import HTTPException

    from orchmesh.platform.coordination import claim, delegate, task_statuses

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        cid = (await client.post("/api/conversations")).json()["id"]
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        parent = await start(service, owner, cid)
        agent = await published(service, owner, execution=True, shareable=True)
        branch = await delegate(service, parent, "a", agent, "汇总", delivery="report")
        async with service.db.sessions.begin() as session:
            peer = await claim(session, branch["task_id"])
        order = {
            "agent_id": agent,
            "task": "查价格",
            "delivery": "report",
            "share_as": "华东报价",
        }
        first = await delegate(service, parent, "b", **order)
        assert await delegate(service, parent, "b", **order) == first
        second = await delegate(service, peer, "c", **{**order, "share_as": "价格参考"})
        assert first["task_id"] == second["task_id"]
        assert not first["reused"] and second["reused"]
        for change in (
            {"delivery": "original"},
            {"task": "换内容"},
            {"share_as": "换标题"},
        ):
            with pytest.raises(HTTPException) as exc:
                await delegate(service, parent, "b", **{**order, **change})
            assert exc.value.status_code == 409
        assert service.client.enqueue_in_transaction.call_count == 3
        summary = await task_statuses(service, peer)
        assert len(summary) == 3
        assert all("prompt" not in t and "id" not in t for t in summary)
        assert all(t["delivery"] == "report" for t in summary if t["parent_id"])
        shared = next(t for t in summary if t["task_id"] == first["task_id"])
        assert shared["parent_id"] == parent.task_id
        assert shared["share_as"] == "华东报价" and shared["assigned"]
        assert not shared["collected"]


async def series(
    app,
    client,
    count=2,
    *,
    delivery="report",
    result_schema=None,
    share_as=None,
    prompt="报价",
):
    import uuid

    from orchmesh.platform.coordination import claim, delegate

    service = configure(app)
    cid = (await client.post("/api/conversations")).json()["id"]
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    root = await start(service, owner, cid, prompt=prompt)
    agent = await published(
        service, owner, execution=delivery != "report", shareable=share_as is not None
    )
    children = []
    for i in range(count):
        tid = (
            await delegate(
                service,
                root,
                f"call-{i}",
                agent,
                f"查价格 {i}",
                share_as=share_as if i == 0 else None,
                delivery=delivery,
                result_schema=result_schema,
            )
        )["task_id"]
        async with service.db.sessions.begin() as session:
            children.append(await claim(session, tid))
    return service, root, *children


def question():
    from orchmesh.platform.pauses import Action

    return Action(
        "ask",
        "question",
        {
            "questions": [
                {
                    "header": "地区",
                    "question": "哪个地区？",
                    "options": [{"label": "华东"}, {"label": "华南"}],
                }
            ]
        },
    )


def answer_for(pause, value="华东"):
    return {
        "pause_id": pause,
        "call_id": "ask",
        "answer": {
            "kind": "question",
            "answers": [{"id": "地区", "selected": [value]}],
        },
    }


async def test_multiple_waits_freeze_different_snapshots_and_atomic_answer(app):

    from orchmesh.platform.lifecycle import Wait, advance, finish
    from orchmesh.platform.pauses import Action, pause

    async with aclosing(await authenticated(app)) as client:
        service, root, left, right = await series(app, client)
        begin = service.db.sessions.begin
        targets = [left.task_id, right.task_id]
        async with begin() as session:
            pid = await pause(
                session,
                root,
                [
                    Action("fast", "wait", {"task_ids": targets, "mode": "any"}),
                    Action("both", "wait", {"task_ids": targets, "mode": "all"}),
                    question(),
                ],
            )
        async with begin() as session:
            await finish(session, service, left, "succeeded", {"summary": "10"})
        async with begin() as session:
            assert isinstance(await advance(session, service, root.task_id, pid), Wait)
            await finish(session, service, right, "failed", {"error": "unknown"})

        send = service.client.send_bulk_in_transaction
        assert send.call_count == 2
        url = f"/api/tasks/{root.task_id}/answers"
        assert (await client.post(url, json=answer_for(pid, "无"))).status_code == 422
        assert (await client.post(url, json=answer_for("stale"))).status_code == 409
        send.side_effect = RuntimeError("dbos rolled back")
        before = send.call_count
        failed = await client.post(url, json=answer_for(pid))
        assert failed.status_code == 500 and "rolled back" not in failed.text
        assert send.call_count == before + 1
        send.side_effect = None
        async with begin() as session:
            assert isinstance(await advance(session, service, root.task_id, pid), Wait)
        for _ in range(2):
            assert (await client.post(url, json=answer_for(pid))).status_code == 200
        assert send.call_count == 4
        assert (await client.post(url, json=answer_for(pid, "华南"))).status_code == 409
        async with begin() as session:
            ready = await advance(session, service, root.task_id, pid)
            assert ready.token.epoch > root.epoch
            assert ready.results["ask"] == {"地区": ["华东"]}
            assert [t["status"] for t in ready.results["fast"]["tasks"]] == [
                "succeeded",
                "running",
            ]
            assert [t["status"] for t in ready.results["both"]["tasks"]] == [
                "succeeded",
                "failed",
            ]
            await finish(session, service, ready.token, "succeeded", {"summary": "10"})
        assert (await client.post(url, json=answer_for(pid))).status_code == 200


async def test_cycles_include_automatic_join_and_reuse_does_not_own_stop(app):
    import pytest

    from orchmesh.platform.coordination import NoLongerActive
    from orchmesh.platform.lifecycle import Wait, advance, confirm_stop, finish
    from orchmesh.platform.pauses import Action, pause

    def wait(target):
        return Action("w", "wait", {"task_ids": [target.task_id], "mode": "all"})

    async with aclosing(await authenticated(app)) as client:
        service, root, a, b = await series(app, client)
        begin = service.db.sessions.begin
        async with begin() as session:
            p = await pause(session, a, [wait(root)])
        async with begin() as session:
            reply = await advance(session, service, a.task_id, p)
            assert "循环" in reply.results["w"]["error"]
            a = reply.token
        async with begin() as session:
            left = await pause(session, a, [wait(b)])
        async with begin() as session:
            right = await pause(session, b, [wait(a)])
        async with begin() as session:
            reply = await advance(session, service, b.task_id, right)
            assert "循环" in reply.results["w"]["error"]
            b = reply.token
        async with begin() as session:
            join = await finish(session, service, root, "succeeded", {"summary": "ok"})
        url = f"/api/conversations/{root.conversation_id}/stop"
        for _ in range(2):
            assert (await client.post(url, json={"task_id": b.task_id})).json() == {
                "status": "cancelling"
            }
        assert service.client.enqueue_in_transaction.call_count == 4
        with pytest.raises(NoLongerActive):
            async with begin() as session:
                await finish(session, service, b, "succeeded", {})
        async with begin() as session:
            await confirm_stop(session, service, b.task_id)
        async with begin() as session:
            assert isinstance(await advance(session, service, root.task_id, join), Wait)
            ready = await advance(session, service, a.task_id, left)
            assert ready.results["w"]["tasks"][0]["status"] == "cancelled"
        async with begin() as session:
            await finish(
                session, service, ready.token, "succeeded", {"summary": "done"}
            )
        async with begin() as session:
            assert await advance(session, service, root.task_id, join) is None
        new = await start(service, root.owner, root.conversation_id, "next")
        assert (await client.post(url, json={"task_id": root.task_id})).json() == {
            "status": "succeeded"
        }
        tasks = (await client.get(url.replace("/stop", "/tasks"))).json()
        assert tasks[-1]["id"] == new.task_id and tasks[-1]["status"] == "running"


async def test_expiration_stops_subtree_and_preserves_the_failure_reason(app):
    from orchmesh.platform.lifecycle import Join, advance, confirm_stop
    from orchmesh.platform.pauses import pause

    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        begin = service.db.sessions.begin
        async with begin() as session:
            pid = await pause(session, root, [question()], question_timeout=0)
        assert (
            await client.post(
                f"/api/tasks/{root.task_id}/answers", json=answer_for(pid)
            )
        ).status_code == 409
        async with begin() as session:
            decision = await advance(session, service, root.task_id, pid)
            assert isinstance(decision, Join)
            join = decision.pause_id
        url = f"/api/conversations/{root.conversation_id}/tasks"
        assert [t["status"] for t in (await client.get(url)).json()] == [
            "waiting",
            "cancelling",
        ]
        async with begin() as session:
            await confirm_stop(session, service, child.task_id)
        async with begin() as session:
            assert await advance(session, service, root.task_id, join) is None
        tasks = (await client.get(url)).json()
        assert [t["status"] for t in tasks] == ["expired", "cancelled"]
        assert "超时" in tasks[0]["error"]


async def test_tree_limit_is_frozen_on_admission_and_does_not_block_reuse(app):
    import uuid

    import pytest
    from fastapi import HTTPException

    from orchmesh.platform.coordination import claim, delegate, reuse

    manager = configure(app)
    manager.settings.max_tasks_per_root = 3
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        agent = await published(manager, owner, shareable=True)
        root = await start(manager, owner, cid)
        manager.settings.max_tasks_per_root = 99
        child = await delegate(manager, root, "first", agent, "one", delivery="report")
        async with manager.db.sessions.begin() as session:
            token = await claim(session, child["task_id"])
        item = await delegate(
            manager, token, "second", agent, "two", share_as="Offer", delivery="report"
        )
        with pytest.raises(HTTPException) as rejected:
            await delegate(manager, token, "next", agent, "third", delivery="report")
        assert rejected.value.status_code == 409
        reused = await reuse(manager, root, "other", item["task_id"])
        assert reused["task_id"] == item["task_id"] and reused["reused"]
        assert manager.client.enqueue_in_transaction.call_count == 3
