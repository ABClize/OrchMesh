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
from test_task_coordination import published, series, start
from toolkit import all_tools, invoke

from orchmesh.platform.admission import delegable_files
from orchmesh.platform.artifacts import collected_outputs, publish_item, store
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
from orchmesh.platform.lifecycle import advance, confirm_stop, finish, stop_tree
from orchmesh.platform.operations import begin_effect
from orchmesh.platform.pauses import Action, pause
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import AgentDefinition, AgentVersion, Delegation, Task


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


async def test_review_and_replay_do_not_change_with_new_candidates_or_versions(app):
    async with aclosing(await authenticated(app)) as client:
        service, root, first, peer = await series(app, client, share_as="华东价格")
        target = await task_result(service, root, first.task_id)
        agent = target["agent_id"]
        options = dict(delivery="report", share_as="市场价格")
        args = (service, peer, "look", agent, "查华南")
        review = await delegate(*args, **options)
        assert review["candidates"] == [
            {"task_id": first.task_id, "share_as": "华东价格", "status": "running"}
        ]
        assert "task_id" not in review and "查价格" not in str(review)
        async with service.db.sessions() as session:
            assert not await session.scalar(
                select(Delegation).where(Delegation.caller_id == peer.task_id)
            )
        exclude = {"reviewed_task_ids": [first.task_id]}
        new = await delegate(
            service, peer, "new", agent, "查华南", **options, **exclude
        )
        assert not new["reused"] and new["parent_id"] == peer.task_id
        assert await delegate(*args, **options) == review
        with pytest.raises(HTTPException):
            await delegate(*args, **options, **exclude)
        exact = await delegate(
            service,
            peer,
            "pin",
            agent,
            "查价格 0",
            version_id=target["version_id"],
            **options,
            **exclude,
        )
        assert exact["reused"] and exact["task_id"] == first.task_id
        async with service.db.sessions.begin() as session:
            old = await session.get(AgentVersion, target["version_id"])
            session.add(
                AgentVersion(id="next", agent_id=agent, definition=old.definition)
            )
            (await session.get(AgentDefinition, agent)).published_version = "next"
        # Retrieving a receipt cannot give an old assignment access to a new version.
        assert await delegate(*args, **options) == review
        with pytest.raises(HTTPException):
            await task_result(service, peer, first.task_id)
        fresh = await delegate(service, peer, "fresh", agent, "查价格 0", **options)
        assert not fresh["reused"] and fresh["version_id"] == "next"
        assert fresh["task_id"] != first.task_id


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
        with pytest.raises(HTTPException):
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
        with pytest.raises(HTTPException) as closed:
            await task_result(service, peer, tid)
        assert closed.value.status_code == 404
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
            assert result["result"] is None and result["artifacts"] == []
            assert "secret" not in str(result) and "opaque" not in str(result)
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
                    reviewed_task_ids=[child.task_id],
                    **options,
                )
            assert conflict.value.status_code == 409
        retry = await delegate(
            service, root, "retry", agent, "查价格 0", retry_of=child.task_id, **options
        )
        assert not retry["reused"] and retry["task_id"] != child.task_id
