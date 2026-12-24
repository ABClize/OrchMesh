"""Discovery is scoped to one tree. A title never conveys access or identity."""

from contextlib import aclosing
from types import SimpleNamespace

import pytest
from conftest import authenticated
from fastapi import HTTPException
from pydantic_ai import CallDeferred
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.test import TestModel as StubModel
from sqlalchemy import select
from test_agent_mcp import authorize_mcp, connection, probe, publish_trial
from test_model_settings import admin
from test_skill_installations import public_skill
from test_task_coordination import answer_for, published, question, series, start
from toolkit import all_tools, invoke

from orchmesh.platform.artifacts import publish_item, store
from orchmesh.platform.context_model import ContextModel
from orchmesh.platform.coordination import (
    NoLongerActive,
    claim,
    delegate,
    require_resources,
    reuse,
    task_result,
    task_statuses,
)
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.lifecycle import Wait, advance, confirm_stop, finish, stop_tree
from orchmesh.platform.operations import begin_effect
from orchmesh.platform.pauses import Action, pause
from orchmesh.platform.sharing import collected_outputs, delegable_files
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import AgentDefinition, AgentVersion, Delegation, Task


async def test_list_distinguishes_observation_joining_and_collection(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, shared, peer = await series(app, client, share_as="报价")

        async def actions(caller):
            page = await invoke(service, caller, "list_agent_tasks", {})
            return {row["task_id"]: row["next_tool"] for row in page["tasks"]}

        assert (await actions(root))[shared.task_id] == "get_task_result"
        assert await actions(peer) == {
            root.task_id: None,
            shared.task_id: "reuse_agent_task",
            peer.task_id: None,
        }
        await invoke(service, peer, "reuse_agent_task", {"task_id": shared.task_id})
        assert (await actions(peer))[shared.task_id] == "get_task_result"


async def test_independent_work_is_private_even_for_identical_prompts(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, peer = await series(app, client, 1)
        closed = (await task_result(service, root, peer.task_id))["agent_id"]
        with pytest.raises(HTTPException) as error:
            await delegate(
                service,
                root,
                "closed",
                closed,
                "private",
                delivery="report",
                share_as="forbidden",
            )
        assert error.value.status_code == 422
        agent = await published(service, root.owner, shareable=True)
        ids = set()
        for call in ("first", "second"):
            receipt = await delegate(
                service, root, call, agent, "private", delivery="report"
            )
            assert not receipt["reused"]
            ids.add(receipt["task_id"])
        assert len(ids) == 2
        async with service.db.sessions() as session:
            rows = await session.scalars(select(Task).where(Task.id.in_(ids)))
            assert all(row.request_key is None for row in rows)
            assert (await session.get(Task, root.task_id)).request_key == "main"
        for row in await task_statuses(service, peer):
            assert not row["can_reuse"] and "share_as" not in row
            assert "private" not in str(row)
            if row["task_id"] in ids:
                with pytest.raises(HTTPException) as missing:
                    await reuse(service, peer, "join", row["task_id"])
                assert missing.value.status_code == 404


@pytest.mark.parametrize("brief", ["查广州仓库存", "查询上海仓的库存"])
async def test_distinct_shared_work_starts_immediately_and_replays_across_versions(
    app, brief
):
    async with aclosing(await authenticated(app)) as client:
        service, root, peer = await series(app, client, 1)
        agent = await published(service, root.owner, shareable=True)
        options = dict(agent_id=agent, delivery="report", share_as="库存")
        target = await delegate(service, root, "first", task="查上海仓库存", **options)
        args = (service, peer, "start_agent_task", {**options, "task": brief}, "look")
        new = await invoke(*args)
        assert not new["reused"] and new["parent_id"] == peer.task_id
        assert new["task_id"] != target["task_id"]
        assert await invoke(*args) == new
        with pytest.raises(PlatformToolError, match="ASSIGNMENT_CONFLICT"):
            await invoke(
                service,
                peer,
                "start_agent_task",
                {**options, "task": "查北京仓库存"},
                "look",
            )
        exact = await delegate(
            service,
            peer,
            "pin",
            task="查上海仓库存",
            version_id=target["version_id"],
            **options,
        )
        assert exact["reused"] and exact["task_id"] == target["task_id"]
        async with service.db.sessions.begin() as session:
            old = await session.get(AgentVersion, target["version_id"])
            session.add(
                AgentVersion(id="next", agent_id=agent, definition=old.definition)
            )
            (await session.get(AgentDefinition, agent)).published_version = "next"
        # Retrieving a receipt cannot give an old assignment access to a new version.
        assert await invoke(*args) == new
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, peer, target["task_id"])
        fresh = await delegate(service, peer, "fresh", task="查上海仓库存", **options)
        assert not fresh["reused"] and fresh["version_id"] == "next"
        assert fresh["task_id"] != target["task_id"]


async def test_reuse_excludes_other_trees_self_and_ancestors(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, shared = await series(app, client, 1, share_as="核对")
        agent = (await task_result(service, root, shared.task_id))["agent_id"]
        branch = await delegate(
            service, shared, "nested", agent, "查证", delivery="report"
        )
        async with service.db.sessions.begin() as session:
            child = await claim(session, branch["task_id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        other = await start(service, root.owner, cid, "elsewhere")
        for caller in (other, shared, child):
            with pytest.raises(HTTPException) as missing:
                await reuse(service, caller, "guess", shared.task_id)
            assert missing.value.status_code == 404
            assert "核对" not in str(await task_statuses(service, caller))


async def collect_later(service, caller, target):
    with pytest.raises(CallDeferred) as deferred:
        await invoke(service, caller, "get_task_result", {"task_id": target.task_id})
    wait = deferred.value.metadata["wait"]
    async with service.db.sessions.begin() as session:
        return await pause(session, caller, [Action("read", "wait", wait)])


async def test_collection_rolls_back_with_the_turn_and_replays_the_same_delivery(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, child, peer = await series(app, client, share_as="报价")
        tid = child.task_id
        await reuse(service, peer, "join", tid)
        pid = await collect_later(service, peer, child)
        begin = service.db.sessions.begin
        async with begin() as session:
            await finish(session, service, child, "succeeded", {"summary": "共 42 元"})

        # Discard the transaction after reading the answer but before commit.
        async with begin() as session:
            candidate = await advance(session, service, peer.task_id, pid)
            assert candidate.results["read"]["result"] == "共 42 元"
            await session.rollback()
        async with begin() as session:
            resumed = await advance(session, service, peer.task_id, pid)
        assert resumed.results == candidate.results
        with pytest.raises(NoLongerActive):
            async with begin() as session:
                await advance(session, service, peer.task_id, pid)
        assert (
            await invoke(service, resumed.token, "get_task_result", {"task_id": tid})
            == resumed.results["read"]
        )
        statuses = await task_statuses(service, resumed.token)
        assert [t["task_id"] for t in statuses if t["collected"]] == [tid]


async def test_collection_refusal_is_indistinguishable_before_and_after_wait(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, target, peer = await series(app, client, share_as="报价")
        tid = target.task_id

        async def denied(caller, task_id):
            with pytest.raises(PlatformToolError) as failure:
                await invoke(service, caller, "get_task_result", {"task_id": task_id})
            return {
                "error": failure.value.code,
                "message": failure.value.public_message,
            }

        # Seeing a task without joining must reveal as little as an unknown ID.
        expected = await denied(peer, "unknown")
        assert expected["error"] == "TASK_UNAVAILABLE"
        assert "list_agent_tasks" in expected["message"]
        assert "can_reuse" in expected["message"]
        assert "reuse_agent_task" in expected["message"]
        assert await denied(peer, tid) == expected
        await reuse(service, peer, "join", tid)
        pid = await collect_later(service, peer, target)
        async with service.db.sessions.begin() as session:
            agent = (await session.get(Task, tid)).agent_id
            await finish(session, service, target, "succeeded", {"summary": "保密"})
            (await session.get(AgentDefinition, agent)).archived = True
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, peer.task_id, pid)
        assert resumed.results["read"] == expected
        assert await denied(resumed.token, tid) == expected


async def test_missing_target_on_wait_replay_does_not_disclose_task_existence(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        cid = (await client.post("/api/conversations")).json()["id"]
        other = await start(service, root.owner, cid, "other")
        with pytest.raises(PlatformToolError) as error:
            await invoke(service, other, "get_task_result", {"task_id": child.task_id})
        # A replay containing a stale ID cannot turn a collection into a status read.
        payload = {"task_ids": [child.task_id], "mode": "all", "collect": {}}
        async with service.db.sessions.begin() as session:
            pid = await pause(session, other, [Action("read", "wait", payload)])
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, other.task_id, pid)
        assert resumed.results["read"] == {
            "error": error.value.code,
            "message": error.value.public_message,
        }


@pytest.mark.parametrize("share_answer", [False, True])
async def test_answer_controls_borrowers_and_future_joins(app, share_answer):
    async with aclosing(await authenticated(app)) as client:
        service, root, child, peer, later = await series(
            app, client, 3, share_as="报价"
        )
        begin = service.db.sessions.begin
        tid = child.task_id
        await reuse(service, peer, "join", tid)
        reading = await collect_later(service, peer, child)
        async with begin() as session:
            pid = await pause(session, child, [question()])
        snapshot = (
            await client.get(f"/api/conversations/{root.conversation_id}")
        ).json()
        [prompt] = snapshot["pending_actions"]
        assert prompt["actions"][0]["shared"] is True
        url = f"/api/tasks/{tid}/answers"
        body = answer_for(pid)
        if share_answer:
            body["answer"]["share_answer"] = True
        # An in-flight delivery and the scope change must roll back with DBOS.
        send = service.client.send_bulk_in_transaction
        send.side_effect = RuntimeError("wake failed")
        assert (await client.post(url, json=body)).status_code == 500
        send.side_effect = None
        async with begin() as session:
            assert (await session.get(Task, tid)).sharing_closed_at is None
            assert isinstance(
                await advance(session, service, peer.task_id, reading), Wait
            )
        for _ in range(2):
            assert (await client.post(url, json=body)).status_code == 200
        body["answer"]["share_answer"] = not share_answer
        assert (await client.post(url, json=body)).status_code == 409
        async with begin() as session:
            resumed = await advance(session, service, tid, pid)
            assert resumed.results == {"ask": {"地区": ["华东"]}}
            read = await advance(session, service, peer.task_id, reading)
        if share_answer:
            assert isinstance(read, Wait)
        else:
            assert read.results["read"]["error"] == "TASK_UNAVAILABLE"
            assert "list_agent_tasks" in read.results["read"]["message"]
            assert "华东" not in str(read.results)
        directory = service.settings.data_dir
        item = await store(directory, tid, "receipt", 0, "region.txt", b"East")
        async with begin() as session:
            await finish(
                session, service, resumed.token, "succeeded", {"summary": "华东"}
            )
            publish_item(session, directory, await session.get(Task, tid), item)
        result = await task_result(service, root, tid)
        assert result["result"] == "华东"
        assert result["artifacts"][0]["can_delegate"] is share_answer
        async with begin() as session:
            caller = await session.get(Task, root.task_id)
            files = await delegable_files(session, caller, {item["id"]})
            assert (item["id"] in files) is share_answer
        offer = next(
            t for t in await task_statuses(service, later) if t["task_id"] == tid
        )
        assert offer["can_reuse"] is share_answer
        assert ("share_as" in offer) is share_answer
        if share_answer:
            async with begin() as session:
                read = await advance(session, service, peer.task_id, reading)
            assert read.results["read"]["result"] == "华东"
            await reuse(service, later, "later", tid)
            assert (await task_result(service, later, tid))["result"] == "华东"
        else:
            with pytest.raises(HTTPException):
                await reuse(service, later, "later", tid)
            with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
                await task_result(service, read.token, tid)
            page = await invoke(service, read.token, "list_agent_tasks", {})
            closed = next(t for t in page["tasks"] if t["task_id"] == tid)
            assert closed["assigned"] and closed["next_tool"] is None


async def test_private_answer_closes_shared_ancestors_but_keeps_original_chain(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, top, peer = await series(app, client, share_as="报价")
        begin = service.db.sessions.begin
        agent = (await task_result(service, root, top.task_id))["agent_id"]
        joined = await reuse(service, peer, "join", top.task_id)
        # An authorized call can be deferred before privacy changes but only
        # persist its wait afterwards. The caller must not become stranded.
        with pytest.raises(CallDeferred) as deferred:
            await invoke(service, peer, "get_task_result", {"task_id": top.task_id})
        wait = deferred.value.metadata["wait"]
        chain = [top]
        for key in ("middle", "leaf"):
            receipt = await delegate(
                service, chain[-1], key, agent, key, delivery="report"
            )
            async with begin() as session:
                chain.append(await claim(session, receipt["task_id"]))
        leaf = chain[-1]
        async with begin() as session:
            pid = await pause(
                session,
                leaf,
                [question(), Action("second", "question", question().payload)],
            )
        task_url = f"/api/tasks/{leaf.task_id}"
        actions = (await client.get(task_url)).json()["actions"]
        assert len(actions) == 2 and all(a["shared"] for a in actions)
        url = f"{task_url}/answers"
        assert (await client.post(url, json=answer_for(pid))).status_code == 200
        [remaining] = (await client.get(task_url)).json()["actions"]
        assert remaining["shared"] is False
        second = {**answer_for(pid), "call_id": "second"}
        second["answer"]["share_answer"] = True
        assert (await client.post(url, json=second)).status_code == 409
        second["answer"]["share_answer"] = False
        assert (await client.post(url, json=second)).status_code == 200
        assert await reuse(service, peer, "join", top.task_id) == joined
        async with begin() as session:
            reading = await pause(session, peer, [Action("read", "wait", wait)])
        async with begin() as session:
            read = await advance(session, service, peer.task_id, reading)
            assert read.results["read"]["error"] == "TASK_UNAVAILABLE"
            chain[-1] = (await advance(session, service, leaf.task_id, pid)).token
            assert all(
                t.sharing_closed_at
                for t in await session.scalars(
                    select(Task).where(Task.id.in_([t.task_id for t in chain]))
                )
            )
        for token, caller in zip(
            reversed(chain), reversed([root, *chain[:-1]]), strict=True
        ):
            with pytest.raises(HTTPException):
                await delegate(
                    service,
                    token,
                    "leak",
                    agent,
                    "answer",
                    delivery="report",
                    share_as="公开结果",
                )
            async with begin() as session:
                await finish(session, service, token, "succeeded", {"summary": "华东"})
            result = await task_result(service, caller, token.task_id)
            assert result["result"] == "华东"
            assert result["private_to_caller"] is True
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, read.token, top.task_id)


async def test_answer_in_private_task_never_opens_sharing_or_file_forwarding(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child = await series(app, client, 1)
        begin = service.db.sessions.begin
        tid = child.task_id
        async with begin() as session:
            pid = await pause(session, child, [question()])
        url = f"/api/tasks/{tid}"
        assert not (await client.get(url)).json()["actions"][0]["shared"]
        body = answer_for(pid)
        body["answer"]["share_answer"] = True
        assert (await client.post(url + "/answers", json=body)).status_code == 409
        assert (
            await client.post(url + "/answers", json=answer_for(pid))
        ).status_code == 200
        async with begin() as session:
            assert (await session.get(Task, tid)).sharing_closed_at
            assert (await session.get(Task, root.task_id)).sharing_closed_at is None


@pytest.mark.parametrize("reason", [None, "内部预算不足"])
async def test_denial_text_is_private_even_after_approval_replay(app, reason):
    async with aclosing(await authenticated(app)) as client:
        service, _, child = await series(app, client, 1, share_as="报价")
        begin = service.db.sessions.begin
        proposal = {
            "operation_id": "op",
            "fingerprint": "fp",
            "tool": "mcp__shop__order",
            "connection": "shop",
            "host": "example.com",
            "arguments": "{}",
        }
        async with begin() as session:
            pid = await pause(session, child, [Action("buy", "approval", proposal)])
        url = f"/api/tasks/{child.task_id}/answers"
        body = {
            "pause_id": pid,
            "call_id": "buy",
            "answer": {"kind": "approval", "approved": False, "reason": reason},
        }
        assert (await client.post(url, json=body)).status_code == 200
        async with begin() as session:
            resumed = await advance(session, service, child.task_id, pid)
            decision = resumed.results["buy"]
            assert not decision.approved
            if reason:
                assert decision.reason == reason
        assert (await client.post(url, json=body)).status_code == 200
        body["answer"] = {"kind": "approval", "approved": True}
        assert (await client.post(url, json=body)).status_code == 409
        async with begin() as session:
            task = await session.get(Task, child.task_id)
            assert bool(task.sharing_closed_at) is bool(reason)


@pytest.mark.parametrize("withdraw", ["before_resume", "after_collection"])
async def test_withdrawal_closes_borrowed_reads_and_file_grants(app, withdraw):
    async with aclosing(await authenticated(app)) as client:
        service, root, child, peer = await series(app, client, share_as="报价")
        await reuse(service, peer, "join", child.task_id)
        pid = await collect_later(service, peer, child)
        begin = service.db.sessions.begin
        async with begin() as session:
            agent = (await session.get(Task, child.task_id)).agent_id
            await finish(session, service, child, "succeeded", {"summary": "敏感结果"})
            if withdraw == "before_resume":
                (await session.get(AgentDefinition, agent)).archived = True
        async with begin() as session:
            resume = await advance(session, service, peer.task_id, pid)
            page = resume.results["read"]
            if withdraw == "before_resume":
                assert page["error"] == "TASK_UNAVAILABLE" and "敏感" not in str(page)
            else:
                assert page["result"] == "敏感结果"
                (await session.get(AgentDefinition, agent)).archived = True
        async with begin() as session:
            relation = await session.scalar(
                select(Delegation).where(
                    Delegation.caller_id == peer.task_id,
                    Delegation.target_id == child.task_id,
                )
            )
            assert bool(relation.collected_at) == (withdraw == "after_collection")
            assert not await session.scalar(
                await collected_outputs(
                    session, peer.owner, peer.conversation_id, [peer.task_id]
                )
            )
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, resume.token, child.task_id)
        assert "share_as" not in str(await task_statuses(service, resume.token))
        assert (await task_result(service, root, child.task_id))["result"] == "敏感结果"
        # A recovered turn may already contain the earlier page. Blocking a
        # second call to get_task_result alone would still send that copy.
        model = ContextModel(StubModel(), RunDeps(service, all_tools(resume.token)))
        messages = [ModelRequest(parts=[ToolReturnPart("get_task_result", page)])]
        if withdraw == "after_collection":
            with pytest.raises(PlatformToolError, match="SHARE_REVOKED"):
                await model.request(messages, None, ModelRequestParameters())
            async with begin() as session:
                with pytest.raises(PlatformToolError, match="SHARE_REVOKED"):
                    await finish(
                        session, service, resume.token, "succeeded", {"summary": "late"}
                    )
        else:
            # The rejected collection never gave this task the report.
            await model.request(messages, None, ModelRequestParameters())
        async with begin() as session:
            await require_resources(session, await session.get(Task, root.task_id))


@pytest.mark.parametrize("emergency", [False, True])
async def test_borrowed_file_in_a_fork_still_needs_the_original_share(app, emergency):
    client, owner = await admin(app)
    async with aclosing(client):
        service, root, parent = await series(app, client, 1)
        skill = await public_skill(client)
        binding = {"id": skill["id"], "revision": skill["revision"]}
        agent = (
            (
                await client.post(
                    "/api/agents",
                    json={
                        "name": "库存核对",
                        "instructions": "检查库存",
                        "shareable": True,
                        "skills": [binding],
                    },
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        await publish_trial(client, service, owner, agent)
        tid = (
            await delegate(
                service,
                parent,
                "report",
                agent,
                "查询",
                delivery="report",
                share_as="库存",
            )
        )["task_id"]
        await reuse(service, root, "join", tid)
        directory = service.settings.data_dir
        item = await store(directory, tid, "report", 0, "stock.txt", b"stock")
        begin = service.db.sessions.begin
        async with begin() as session:
            child = await claim(session, tid)
            publish_item(session, directory, await session.get(Task, tid), item)
            await finish(session, service, child, "succeeded", {"summary": "库存"})
        await task_result(service, root, tid)
        for token in (parent, root):
            async with begin() as session:
                await finish(session, service, token, "succeeded", {"summary": "完成"})

        source = f"/api/conversations/{root.conversation_id}"
        cid = (await client.post(source + "/fork")).raise_for_status().json()["id"]
        folder = f"/api/conversations/{cid}"
        files = folder + "/inputs?delegable=true"
        assert [r["id"] for r in (await client.get(files)).json()] == [item["id"]]
        next_id = await service.admit(
            root.owner, cid, "继续", "next", delegable_file_ids=[item["id"]]
        )
        async with begin() as session:
            token = await claim(session, next_id)
            actor = await session.get(Task, next_id)
            assert await delegable_files(session, actor, {item["id"]})
            if not emergency:
                (await session.get(AgentDefinition, agent)).archived = True
        if emergency:
            response = await client.put(
                f"/api/skills/{skill['id']}/state?emergency=true",
                json={"enabled": False, "revision": skill["revision"]},
            )
            assert response.raise_for_status().json()["stopping"] == 1
            async with begin() as session:
                assert (await session.get(Task, next_id)).status == "cancelling"
                assert (await session.get(Task, tid)).status == "succeeded"
            return
        assert (await client.get(files)).json() == []
        async with begin() as session:
            actor = await session.get(Task, next_id)
            assert not await delegable_files(session, actor, {item["id"]})
        mounted = SimpleNamespace(
            instance_id="running", evidence={"inputs": [item["id"]]}
        )
        with pytest.raises(PlatformToolError, match="INPUT_REVOKED"):
            await service.sandboxes.prepare(token, mounted, directory)


@pytest.mark.parametrize("change", ["skill", "connection", "catalog", "consent"])
async def test_revocation_closes_borrowed_grants_but_keeps_owner_artifacts(app, change):
    author, uid = await admin(app)
    async with (
        aclosing(author),
        aclosing(await authenticated(app, "two@example.com")) as user,
    ):
        service, root, peer, observer = await series(app, user)
        skill = await public_skill(author)
        server = await connection(author, "orders")
        binding = {"id": skill["id"], "revision": skill["revision"]}
        agent = (
            (
                await author.post(
                    "/api/agents",
                    json={
                        "name": "订单核对",
                        "instructions": "检查订单",
                        "shareable": True,
                        "skills": [binding],
                        "mcps": [{"id": server["id"]}],
                    },
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        await publish_trial(author, service, uid, agent)
        await connection(user, "orders", "caller-secret")
        grant_id, _ = await authorize_mcp(user, agent)
        options = {"delivery": "report", "share_as": "报价明细"}
        tid = (await delegate(service, root, "new", agent, "查订单", **options))[
            "task_id"
        ]
        await reuse(service, peer, "join", tid)
        directory = service.settings.data_dir
        item = await store(directory, tid, "result", 0, "report.txt", b"proof")
        async with service.db.sessions.begin() as session:
            child = await claim(session, tid)
            publish_item(session, directory, await session.get(Task, tid), item)
            await finish(session, service, child, "succeeded", {"summary": "授权报告"})

        assert (await task_result(service, peer, tid))["result"] == "授权报告"
        assert "报价明细" in str(await task_statuses(service, observer))

        async def shared_files():
            async with service.db.sessions() as session:
                actor = await session.get(Task, peer.task_id)
                return await delegable_files(session, actor, {item["id"]})

        assert item["id"] in await shared_files()
        mounted = SimpleNamespace(
            instance_id="running", evidence={"inputs": [item["id"]]}
        )
        assert item["id"] in await service.sandboxes.prepare(peer, mounted, directory)
        helper = await published(service, root.owner, name="文档助手", execution=True)
        use = await delegate(
            service,
            peer,
            "use",
            helper,
            "分析已领取报告",
            delivery="report",
            input_ids=[item["id"]],
        )
        async with service.db.sessions.begin() as session:
            worker = await claim(session, use["task_id"])
        assert item["id"] in await service.sandboxes.prepare(worker, mounted, directory)

        if change == "consent":
            (
                await user.delete(
                    f"/api/agents/{agent}/mcp-access", params={"grant_id": grant_id}
                )
            ).raise_for_status()
            await authorize_mcp(user, agent)
        elif change == "skill":
            response = await author.put(
                f"/api/skills/{skill['id']}/state",
                json={"enabled": False, "revision": skill["revision"]},
            )
            response.raise_for_status()
        elif change == "catalog":
            await probe(author, server, param="integer")
        else:
            response = await author.put(
                f"/api/mcp/{server['id']}",
                json={"url": server["url"], "token": "rotated"},
            )
            response.raise_for_status()
            await probe(author, server)

        assert "报价明细" not in str(await task_statuses(service, observer))
        with pytest.raises(HTTPException) as denied:
            await reuse(service, observer, "late", tid)
        assert denied.value.status_code == 404
        if change == "consent":
            fresh = await delegate(
                service, observer, "auto", agent, "查订单", **options
            )
            assert fresh["task_id"] != tid
        else:
            with pytest.raises(HTTPException):
                await delegate(service, observer, "auto", agent, "查订单", **options)
        with pytest.raises(PlatformToolError, match="TASK_UNAVAILABLE"):
            await task_result(service, peer, tid)
        assert not await shared_files()
        with pytest.raises(ValueError, match="INPUT_REVOKED"):
            await service.sandboxes.prepare(worker, mounted, directory)
        with pytest.raises(PlatformToolError, match="SHARE_REVOKED"):
            await service.sandboxes.prepare(peer, mounted, directory)
        assert (await task_result(service, root, tid))["result"] == "授权报告"
        result = await user.get("/api/workspace/file", params={"path": item["path"]})
        assert result.raise_for_status().content == b"proof"


async def test_cancelling_creator_keeps_borrower_and_flags_unknown_effects(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, owner, peer = await series(app, client)
        agent = await published(service, root.owner, shareable=True)
        item = await delegate(
            service, owner, "job", agent, "外部请求", delivery="report", share_as="核对"
        )
        tid = item["task_id"]
        await reuse(service, peer, "join", tid)
        begin = service.db.sessions.begin
        async with begin() as session:
            child = await claim(session, tid)
            await begin_effect(
                session,
                await session.get(Task, tid),
                "opaque",
                "mcp__send",
                {"private": "secret"},
            )
        pid = await collect_later(service, peer, child)
        async with begin() as session:
            await stop_tree(session, service, await session.get(Task, owner.task_id))
        with pytest.raises(NoLongerActive):
            await delegate(
                service,
                owner,
                "job",
                agent,
                "外部请求",
                delivery="report",
                share_as="核对",
            )
        with pytest.raises(HTTPException):
            await reuse(service, root, "late", tid)
        async with begin() as session:
            await confirm_stop(session, service, tid)
            await confirm_stop(session, service, owner.task_id)
        async with begin() as session:
            resume = await advance(session, service, peer.task_id, pid)
            result = resume.results["read"]
            assert result["status"] == "cancelled" and result["unconfirmed_operations"]
            assert "不能自动重做" in result["warning"]
            assert "另取新证据" not in str(result) and "另行委派" not in str(result)
            assert result["result"] is None and result["artifacts"] == []
            assert "secret" not in str(result) and "opaque" not in str(result)
        assert (
            await invoke(service, resume.token, "get_task_result", {"task_id": tid})
            == result
        )
        assert not any(
            t["collected"] for t in await task_statuses(service, resume.token)
        )
        with pytest.raises(HTTPException) as conflict:
            await delegate(
                service, resume.token, "redo", agent, "外部请求", delivery="report"
            )
        assert conflict.value.status_code == 409


async def test_failed_share_needs_an_explicit_retry_from_its_creator(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, child, peer = await series(app, client, share_as="报价")
        agent = (await task_result(service, root, child.task_id))["agent_id"]
        await reuse(service, peer, "join", child.task_id)
        async with service.db.sessions.begin() as session:
            await finish(
                session, service, child, "failed", {"error": "private failure"}
            )
        page = await invoke(
            service, root, "get_task_result", {"task_id": child.task_id}
        )
        assert page["error"] == "private failure"
        assert "独立复核" in page["unavailable"] and "新证据" in page["unavailable"]
        assert "旧结果仅供对照" in page["unavailable"]
        listing = await invoke(service, peer, "list_agent_tasks", {})
        failed = next(r for r in listing["tasks"] if r["task_id"] == child.task_id)
        assert not failed["can_reuse"] and failed["next_tool"] == "get_task_result"
        result = await task_result(service, peer, child.task_id)
        assert result["status"] == "failed" and "private failure" not in str(result)
        options = dict(delivery="report", share_as="新标题")
        for actor in (root, peer):
            with pytest.raises(HTTPException) as conflict:
                await delegate(
                    service,
                    actor,
                    "implicit",
                    agent,
                    "查价格 0",
                    **options,
                )
            assert conflict.value.status_code == 409
        retry = await delegate(
            service, root, "retry", agent, "查价格 0", retry_of=child.task_id, **options
        )
        assert not retry["reused"] and retry["task_id"] != child.task_id
