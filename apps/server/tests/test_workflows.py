"""Workflow calls through the same model tools, HTTP views and task lifecycle."""

from contextlib import aclosing

from conftest import authenticated
from test_task_coordination import series
from toolkit import invoke

from orchmesh.platform.turn import prepare
from orchmesh.storage import Task


async def tool(service, token, name, args, key="discover"):
    async with service.db.sessions.begin() as session:
        turn = await prepare(session, await session.get(Task, token.task_id), token)
    return await invoke(service, token, name, args, key, turn=turn)


async def test_discovery_describes_required_inputs_without_launching_a_job(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        page = await tool(service, root, "discover_workflows", {"query": "装箱复核"})
        (item,) = page["workflows"]
        assert item["workflow_id"] == "packing"
        assert item["version_id"] == "packing-v1"
        assert item["inputs"]["required"] == ["cups", "capacity"]
        assert service.client.enqueue_in_transaction.call_count == 1


def packing(**inputs):
    return dict(workflow_id="packing", version_id="packing-v1", inputs=inputs)


async def test_fixed_workflow_receipt_and_input_validation(app):
    import pytest
    from fastapi import HTTPException

    from orchmesh.platform.tool_errors import PlatformToolError

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        call = "start_background_workflow"
        order = packing(cups=38, capacity=9)
        for bad in (
            packing(cups=38),
            packing(cups=True, capacity=9),
            packing(cups=0, capacity=9),
            packing(cups=38, capacity="9"),
            packing(cups=38, capacity=9, price=0),
            {**order, "version_id": "stale"},
            {**order, "workflow_id": "private"},
            {**order, "input_ids": ["not-authorized"]},
        ):
            with pytest.raises((HTTPException, PlatformToolError)):
                await tool(service, root, call, bad, "job")
        job = await tool(service, root, call, order, "job")
        assert job["status"] == "accepted" and job["background"]
        assert job["executor"] == {
            "kind": "workflow",
            "id": "packing",
            "version_id": "packing-v1",
            "name": "装箱复核",
        }
        assert await tool(service, root, call, order, "job") == job
        assert service.client.enqueue_in_transaction.call_count == 2
        calls = (
            await client.get(f"/api/conversations/{root.conversation_id}/graph")
        ).json()["calls"]
        node = next(c for c in calls if c["id"] == job["task_id"])
        assert node["kind"] == "background" and node["status"] == "accepted"
        assert node["workflow_id"] == "packing" and node["version_id"] == "packing-v1"
        items = (
            await client.get(f"/api/conversations/{root.conversation_id}/tasks")
        ).json()
        listing = next(t for t in items if t["id"] == job["task_id"])
        assert (
            listing["workflow_id"] == "packing"
            and listing["version_id"] == "packing-v1"
        )


async def run_step(service, tid):
    from orchmesh.platform import workflow_runtime
    from orchmesh.platform.coordination import claim

    async with service.db.sessions.begin() as session:
        token = await claim(session, tid)
        await session.flush()
    async with service.db.sessions.begin() as session:
        return await workflow_runtime.advance(session, service, token)


async def test_packing_executes_exact_rules_and_reports_to_the_original_chat_once(app):
    from test_background import deliver

    from orchmesh.platform.lifecycle import finish

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        for cups, expected in [(38, (5, 2, 7)), (36, (4, 9, 0)), (2, (1, 2, 7))]:
            job = await tool(
                service,
                root,
                "start_background_workflow",
                packing(cups=cups, capacity=9),
                str(cups),
            )
            tid = job["task_id"]
            assert await run_step(service, tid) is None
            detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
            assert detail["status"] == "succeeded"
            assert [n["id"] for n in detail["workflow_steps"]] == [
                "input",
                "packing",
                "output",
            ]
            result = detail["workflow_steps"][-1]["output"]
            assert (
                result["boxes"],
                result["last_box_cups"],
                result["empty_slots"],
            ) == expected
            assert not detail["messages"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "已受理"})
        await deliver(service, tid)
        await deliver(service, tid)
        graph = (
            await client.get(f"/api/conversations/{root.conversation_id}/graph")
        ).json()
        (report,) = [n for n in graph["calls"] if n["kind"] == "report"]
        from orchmesh.platform.background import reports

        async with service.db.sessions() as session:
            jobs = await reports(session, await session.get(Task, report["id"]))
        assert len(jobs) == 3 and jobs[0]["workflow_version_id"] == "packing-v1"
        assert "尾箱 2 杯，空 7" in jobs[0]["result"]


async def shipping_setup(service, root, client):
    from test_task_coordination import published

    from orchmesh.storage import AgentDefinition

    stock = await published(service, root.owner, "库存助手", execution=True)
    pack = await published(service, root.owner, "包装助手")
    async with service.db.sessions() as session:
        bindings = {}
        for key, agent_id in (("stock", stock), ("packaging", pack)):
            agent = await session.get(AgentDefinition, agent_id)
            bindings[key] = {
                "agent_id": agent_id,
                "version_id": agent.published_version,
            }
    response = await client.post("/api/workflows/shipping", json=bindings)
    assert response.status_code == 201, response.text
    return response.json(), bindings


def shipping(flow, cups=38):
    return {
        "workflow_id": flow["workflow_id"],
        "version_id": flow["version_id"],
        "inputs": {"cups": cups, "capacity": 9, "warehouse": "东仓"},
    }


async def test_private_shipping_flow_requires_visible_exact_version_and_contract(app):
    import pytest

    from orchmesh.platform.tool_errors import PlatformToolError

    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, client, 0)
        flow, bindings = await shipping_setup(service, root, client)
        catalog = await tool(service, root, "discover_workflows", {"query": "出货复核"})
        assert catalog["workflows"][0]["version_id"] == flow["version_id"]
        _, stranger = await series(app, other, 0)
        page = await tool(
            service, stranger, "discover_workflows", {"query": "出货复核"}
        )
        assert not page["workflows"]
        with pytest.raises(PlatformToolError):
            await tool(
                service,
                stranger,
                "start_background_workflow",
                shipping(flow),
                "foreign",
            )
        assert (
            await client.post("/api/workflows/shipping", json=bindings)
        ).status_code == 409
        changed = await client.post(
            "/api/workflows/shipping",
            json={
                **bindings,
                "expected_version_id": flow["version_id"],
                "stock": bindings["packaging"],
            },
        )
        assert changed.status_code == 422


async def children(client, cid, tid):
    graph = (
        (await client.get(f"/api/conversations/{cid}/graph")).raise_for_status().json()
    )
    return {n["agent_id"]: n for n in graph["calls"] if n["parent_id"] == tid}


async def resume_flow(service, tid, pid):
    from orchmesh.platform import lifecycle, workflow_runtime

    async with service.db.sessions.begin() as session:
        decision = await lifecycle.advance(session, service, tid, pid)
    assert isinstance(decision, lifecycle.Resume)
    async with service.db.sessions.begin() as session:
        return await workflow_runtime.advance(session, service, decision.token)


async def test_parallel_agents_partial_box_waits_for_both_and_reads_verified_stock(app):
    from test_child_delivery import settle

    from orchmesh.platform import artifacts
    from orchmesh.platform.coordination import claim
    from orchmesh.platform.lifecycle import finish
    from orchmesh.platform.operations import local_receipt

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        flow, bindings = await shipping_setup(service, root, client)
        job = await tool(
            service, root, "start_background_workflow", shipping(flow), "order"
        )
        tid = job["task_id"]
        pid = await run_step(service, tid)
        calls = await children(client, root.conversation_id, tid)
        assert len(calls) == 2 and pid
        stock = calls[bindings["stock"]["agent_id"]]["id"]
        pack = calls[bindings["packaging"]["agent_id"]]["id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, pack)
            prompt = (await session.get(Task, pack)).inputs.request_body["prompt"]
            assert '"capacity": 9' in prompt and '"cups": 38' in prompt
            assert '"full_boxes": 4' in prompt and "东仓" not in prompt
            await finish(session, service, token, "succeeded", {"summary": "请垫隔板"})
        pid = await resume_flow(service, tid, pid)
        assert pid and len(await children(client, root.conversation_id, tid)) == 2
        async with service.db.sessions.begin() as session:
            token = await claim(session, stock)
            task = await session.get(Task, stock)
            item = await artifacts.store(
                service.settings.data_dir,
                stock,
                "stock",
                0,
                "stock.json",
                b'{"available_boxes":4}',
            )
            session.add(
                local_receipt(
                    task,
                    "stock",
                    "present",
                    {},
                    {"kind": "orchmesh.files.v1", "files": [item]},
                )
            )
            await session.flush()
            await settle(session, service, token, "present", item["id"])
        assert await resume_flow(service, tid, pid) is None
        detail = (await client.get(f"/api/tasks/{tid}")).json()
        assert detail["status"] == "succeeded"
        assert detail["result"].endswith(
            "库存不足。\n\n包装助手建议（仅供参考）\n\n请垫隔板"
        )
        steps = {s["id"]: s for s in detail["workflow_steps"]}
        assert steps["full"]["status"] == "skipped"
        assert steps["output"]["output"]["sufficient"] is False
        assert steps["output"]["output"]["available_boxes"] == 4


async def upgrade(service, binding):
    import uuid

    from orchmesh.storage import AgentDefinition, AgentVersion

    async with service.db.sessions.begin() as session:
        agent = await session.get(AgentDefinition, binding["agent_id"])
        old = await session.get(AgentVersion, binding["version_id"])
        version = str(uuid.uuid4())
        session.add(
            AgentVersion(
                id=version,
                agent_id=agent.id,
                definition={**old.definition, "instructions": "新版规则"},
            )
        )
        agent.published_version = version
        agent.revision += 1
    return {**binding, "version_id": version}


async def test_version_bound_at_publication_and_normal_withdrawal_honors_admission(app):
    import pytest
    from fastapi import HTTPException

    from orchmesh.platform.coordination import delegate
    from orchmesh.platform.tool_errors import PlatformToolError

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        v1, bindings = await shipping_setup(service, root, client)
        call = "start_background_workflow"
        order = shipping(v1)
        first = await tool(service, root, call, order, "first")
        old = bindings["stock"]
        new = await upgrade(service, old)
        second = await tool(service, root, call, order, "second")
        with pytest.raises(HTTPException, match="智能体已更新"):
            await delegate(
                service,
                root,
                "forged",
                old["agent_id"],
                "read",
                version_id=old["version_id"],
                delivery="report",
            )
        v2 = (
            (
                await client.post(
                    "/api/workflows/shipping",
                    json={
                        **bindings,
                        "stock": new,
                        "expected_version_id": v1["version_id"],
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        assert await tool(service, root, call, order, "first") == first
        with pytest.raises(PlatformToolError):
            await tool(service, root, call, order, "stale")
        third = await tool(service, root, call, shipping(v2, 36), "third")
        path = f"/api/agents/{old['agent_id']}/unpublish"
        (await client.post(path, json={"expected_revision": 2})).raise_for_status()
        with pytest.raises(PlatformToolError):
            await tool(service, root, call, shipping(v2), "withdrawn")
        for job, expected, count in [
            (first, old, 2),
            (second, old, 2),
            (third, new, 1),
        ]:
            tid = job["task_id"]
            assert await run_step(service, tid)
            work = await children(client, root.conversation_id, tid)
            assert len(work) == count
            assert work[old["agent_id"]]["version_id"] == expected["version_id"]


async def test_emergency_withdrawal_blocks_pending_nodes_and_stops_only_affected_trees(
    app,
):
    import pytest

    from orchmesh.platform.coordination import NoLongerActive, claim

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        flow, bindings = await shipping_setup(service, root, client)
        call = "start_background_workflow"
        queued = await tool(service, root, call, shipping(flow), "queued")
        running = await tool(service, root, call, shipping(flow), "running")
        independent = await tool(
            service, root, call, packing(cups=1, capacity=9), "other"
        )
        assert await run_step(service, running["task_id"])
        path = f"/api/agents/{bindings['stock']['agent_id']}/unpublish"
        result = await client.post(
            path, params={"emergency": "true"}, json={"expected_revision": 1}
        )
        assert result.raise_for_status().json()["stopping"] == 2
        async with service.db.sessions.begin() as session:
            with pytest.raises(NoLongerActive):
                await claim(session, queued["task_id"])
        work = await children(client, root.conversation_id, running["task_id"])
        assert len(work) == 2 and {w["status"] for w in work.values()} == {"cancelling"}
        assert await run_step(service, independent["task_id"]) is None


async def test_pinned_mcp_consent_is_separate_and_revocable_before_dispatch(app):
    import uuid

    import pytest
    from test_agent_mcp import authorize_mcp, connection, publish_trial
    from test_platform import DEFINITION
    from test_task_coordination import published

    from orchmesh.platform.tool_errors import PlatformToolError
    from orchmesh.storage import AgentDefinition

    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as caller,
    ):
        service, root = await series(app, caller, 0)
        uid = uuid.UUID((await author.get("/api/me")).json()["id"])
        remote = await connection(author, "warehouse")
        await connection(caller, "warehouse", "caller-secret")
        stock = (
            (
                await author.post(
                    "/api/agents", json={**DEFINITION, "mcps": [{"id": remote["id"]}]}
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        version = (await publish_trial(author, service, uid, stock))[
            "published_version"
        ]
        pack = await published(service, root.owner)
        async with service.db.sessions() as session:
            pack_version = (await session.get(AgentDefinition, pack)).published_version
        old = {"agent_id": stock, "version_id": version}
        flow = (
            (
                await caller.post(
                    "/api/workflows/shipping",
                    json={
                        "stock": old,
                        "packaging": {"agent_id": pack, "version_id": pack_version},
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        new = await upgrade(service, old)
        latest, _ = await authorize_mcp(caller, stock)
        page = await tool(service, root, "discover_workflows", {"query": "出货复核"})
        assert page["workflows"] == []
        call = "start_background_workflow"
        with pytest.raises(PlatformToolError, match="DEPENDENCY_UNAVAILABLE"):
            await tool(service, root, call, shipping(flow), "missing")
        url = f"/api/agents/{stock}/mcp-access"
        preview = (
            (await caller.get(url, params={"version_id": version}))
            .raise_for_status()
            .json()
        )
        assert preview["version_id"] == version and not preview["granted"]
        grant = (
            (
                await caller.put(
                    url,
                    json={
                        "version_id": version,
                        "confirmation": preview["confirmation"],
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        job = await tool(service, root, call, shipping(flow), "ok")
        queued = await tool(service, root, call, shipping(flow), "queued")
        assert await run_step(service, job["task_id"])
        tasks = await children(caller, root.conversation_id, job["task_id"])
        assert tasks[stock]["version_id"] == version
        (
            await caller.post(
                "/api/workflows/shipping",
                json={
                    "stock": new,
                    "packaging": {"agent_id": pack, "version_id": pack_version},
                    "expected_version_id": flow["version_id"],
                },
            )
        ).raise_for_status()
        info = (await caller.get("/api/workflows")).raise_for_status().json()[-1]
        (prior,) = info["previous_access"]
        assert prior["version_id"] == version and prior["grant_id"] == grant["grant_id"]
        assert (
            await caller.get(url, params={"version_id": version})
        ).status_code == 409
        response = await caller.delete(
            url, params={"grant_id": grant["grant_id"], "emergency": True}
        )
        assert response.raise_for_status().json()["stopping"] == 2
        status = (await caller.get(url)).json()
        assert (
            status["granted"]
            and status["grant_id"] == latest
            and status["version_id"] == new["version_id"]
        )
        assert not (await caller.get("/api/workflows")).json()[-1]["previous_access"]
        assert (await caller.get(f"/api/tasks/{queued['task_id']}")).json()[
            "status"
        ] == "cancelling"


async def test_failure_cancels_sibling_rejects_late_success_and_closes_steps(app):
    import pytest

    from orchmesh.platform import lifecycle
    from orchmesh.platform.coordination import NoLongerActive, claim

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        flow, bindings = await shipping_setup(service, root, client)
        job = await tool(
            service, root, "start_background_workflow", shipping(flow), "failure"
        )
        tid = job["task_id"]
        pid = await run_step(service, tid)
        calls = await children(client, root.conversation_id, tid)
        stock = calls[bindings["stock"]["agent_id"]]["id"]
        pack = calls[bindings["packaging"]["agent_id"]]["id"]
        async with service.db.sessions.begin() as session:
            packing_claim = await claim(session, pack)
            stock_claim = await claim(session, stock)
            await lifecycle.finish(
                session, service, stock_claim, "failed", {"error": "库存不可用"}
            )
        join = await resume_flow(service, tid, pid)
        assert join
        async with service.db.sessions.begin() as session:
            with pytest.raises(NoLongerActive):
                await lifecycle.finish(
                    session, service, packing_claim, "succeeded", {"summary": "迟到"}
                )
            await lifecycle.confirm_stop(session, service, pack)
        async with service.db.sessions.begin() as session:
            assert await lifecycle.advance(session, service, tid, join) is None
        detail = (await client.get(f"/api/tasks/{tid}")).raise_for_status().json()
        assert detail["status"] == "failed" and "核对库存" in detail["error"]
        steps = {s["id"]: s for s in detail["workflow_steps"]}
        assert steps["stock"]["status"] == "failed"
        assert steps["packaging"]["status"] == "cancelled"
        assert steps["output"]["output"] is None
        assert not any(n["status"] in ("waiting", "pending") for n in steps.values())


async def test_stopped_workflow_keeps_unknown_operation_visible_in_original_chat(app):
    from test_background import deliver

    from orchmesh.platform import lifecycle
    from orchmesh.platform.coordination import claim
    from orchmesh.storage import Operation

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        flow, bindings = await shipping_setup(service, root, client)
        job = await tool(
            service, root, "start_background_workflow", shipping(flow, 36), "stop"
        )
        tid = job["task_id"]
        await run_step(service, tid)
        calls = await children(client, root.conversation_id, tid)
        stock = calls[bindings["stock"]["agent_id"]]["id"]
        async with service.db.sessions.begin() as session:
            await lifecycle.finish(
                session, service, root, "succeeded", {"summary": "已安排"}
            )
            await claim(session, stock)
            session.add(
                Operation(
                    task_id=stock,
                    operation_id="missing",
                    writer_epoch=1,
                    tool="mcp__journal__shipment_receipt",
                    effect_ref="shipment",
                )
            )
        await lifecycle.stop(service, root.owner, root.conversation_id, tid)
        async with service.db.sessions.begin() as session:
            await lifecycle.confirm_stop(session, service, stock)
        async with service.db.sessions.begin() as session:
            await lifecycle.confirm_stop(session, service, tid)
        await deliver(service, tid)
        detail = (await client.get(f"/api/tasks/{stock}")).raise_for_status().json()
        assert detail["notices"][0]["operation_id"] == "missing"
        async with service.db.sessions() as session:
            task = await session.get(Task, tid)
            report = await session.get(Task, task.reported_by)
            text = report.inputs.request_body["workflow_report"]
            assert "已停止" in text and "结果未知" in text and "核实" in text


async def test_mixed_report_excludes_fixed_facts_from_reviewer_and_publishes_both(
    app, monkeypatch
):
    from unittest.mock import AsyncMock

    from pydantic_ai import Conversation
    from pydantic_ai.messages import ModelResponse, TextPart
    from test_background import deliver, dispatch

    from orchmesh.platform import history, lifecycle
    from orchmesh.platform.coordination import claim

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        flow = await tool(
            service,
            root,
            "start_background_workflow",
            packing(cups=38, capacity=9),
            "flow",
        )
        job = await dispatch(service, root, "查运费")
        await run_step(service, flow["task_id"])
        async with service.db.sessions.begin() as session:
            token = await claim(session, job["task_id"])
            await lifecycle.finish(
                session, service, token, "succeeded", {"summary": "费率 7 元"}
            )
            await lifecycle.finish(
                session, service, root, "succeeded", {"summary": "已安排"}
            )
        await deliver(service, root.task_id)
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, flow["task_id"])
            token = await claim(session, task.reported_by)
            report = await session.get(Task, task.reported_by)
            turn = await prepare(session, report, token)
            assert "费率 7 元" in turn.material and "尾箱" not in turn.material
            answer = "运费为 7 元。"
            conversation = Conversation(
                conversation_id=report.session_id,
                messages=[ModelResponse(parts=[TextPart(answer)])],
                new_message_index=0,
            )
            save = AsyncMock(return_value={})
            monkeypatch.setattr(history, "save", save)
            await lifecycle.publish_turn(
                session, service, token, conversation, answer, {}
            )
            saved = save.await_args.args[2].messages
            assert len(saved) == 2 and "尾箱 2 杯" in saved[-1].parts[0].content
        detail = (
            (await client.get(f"/api/tasks/{token.task_id}")).raise_for_status().json()
        )
        assert detail["result"].startswith("运费为 7 元。\n\n装箱复核 · 已完成")
        assert detail["result"].count("尾箱 2 杯") == 1
        assert all(isinstance(message, ModelResponse) for message in saved)
