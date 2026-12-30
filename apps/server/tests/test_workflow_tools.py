"""Direct workflow tools exercise HTTP, the task lifecycle and the MCP transport."""

from contextlib import aclosing

from conftest import authenticated
from test_mcp_runtime import endpoint
from test_task_coordination import configure
from test_workflow_studio import DRAFTS


async def catalog(client, url):
    data = {
        "name": "warehouse",
        "tool_loading": "on-demand",
        "url": url,
        "transport": "streamable-http",
        "token": "local-mcp-acceptance-token",
        "headers": {"X-Acceptance-Key": "header-proof"},
    }
    dest = (await client.post("/api/mcp", json=data)).raise_for_status().json()["id"]
    probe = await client.post(f"/api/mcp/{dest}/probe", json={"id": dest})
    assert probe.raise_for_status().json()["ok"]
    response = (await client.get(DRAFTS + "/tools")).raise_for_status()
    assert "local-mcp-acceptance-token" not in response.text
    assert "header-proof" not in response.text
    (choice,) = response.json()
    assert choice["name"] == "get_marker"
    assert choice["parameters"] == {"value": "text"}
    assert choice["required"] == ["value"]
    return choice


def graph(choice):
    return {
        "name": "核验签收",
        "nodes": [
            {
                "id": "order",
                "name": "订单",
                "operation": "input",
                "inputs": {"code": "text"},
            },
            {
                "id": "lookup",
                "name": "查签收",
                "operation": "mcp",
                "tool": choice,
                "fields": {"value": "order.code"},
            },
            {
                "id": "end",
                "name": "结果",
                "operation": "output",
                "fields": {"proof": "lookup.result"},
            },
        ],
    }


def consent(draft, choice):
    return {
        "revision": draft["revision"],
        "version_id": draft["candidate_id"],
        "tools": {"lookup": choice["key"]},
    }


def trial(request="lookup"):
    return {"revision": 1, "request_id": request, "inputs": {"code": "shipment-42"}}


async def test_direct_grant_requires_owner_exact_tool_and_version(app):
    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
        endpoint("streamable-http") as (url, effects, _),
    ):
        service.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
        choice = await catalog(client, url)
        assert (await other.get(DRAFTS + "/tools")).json() == []
        draft = (
            (await client.post(DRAFTS, json=graph(choice))).raise_for_status().json()
        )
        path = DRAFTS + "/" + draft["id"]
        grant = consent(draft, choice)
        assert (await other.post(path + "/access", json=grant)).status_code == 404
        assert (await client.post(path + "/trials", json=trial())).status_code == 403
        altered = {**grant, "tools": {"lookup": "wrong"}}
        assert (await client.post(path + "/access", json=altered)).status_code == 409
        copy = (await other.post(DRAFTS, json=graph(choice))).raise_for_status().json()
        foreign = await other.post(
            DRAFTS + "/" + copy["id"] + "/access", json=consent(copy, choice)
        )
        assert foreign.status_code == 409
        (await client.post(path + "/access", json=grant)).raise_for_status()
        assert (await client.post(path + "/trials", json=trial())).status_code == 202
        change = {"revision": 1, "graph": {**graph(choice), "name": "核验签收二版"}}
        (await client.put(path, json=change)).raise_for_status()
        newer = {**trial("new"), "revision": 2}
        assert (await client.post(path + "/trials", json=newer)).status_code == 403
        assert effects == []


async def run_until_approval(client, service, url, *, build=graph, code="shipment-42"):
    from orchmesh.platform import workflow_runtime
    from orchmesh.platform.coordination import claim

    service.settings.mcp_trusted_origins = [url.rsplit("/", 1)[0]]
    choice = await catalog(client, url)
    flow = build(choice)
    doc = (await client.post(DRAFTS, json=flow)).raise_for_status().json()
    path = DRAFTS + "/" + doc["id"]
    body = consent(doc, choice)
    body["tools"] = {n["id"]: n["tool"]["key"] for n in flow["nodes"] if "tool" in n}
    grant = (await client.post(path + "/access", json=body)).raise_for_status().json()
    request = trial()
    request["inputs"] = {"code": code}
    tid = (
        (await client.post(path + "/trials", json=request))
        .raise_for_status()
        .json()["id"]
    )
    async with service.db.sessions.begin() as session:
        token = await claim(session, tid)
    async with service.db.sessions.begin() as session:
        job = await workflow_runtime.advance(session, service, token)
    assert job is not None
    result = await workflow_runtime.invoke_tool(service, token, job)
    async with service.db.sessions.begin() as session:
        pid = await workflow_runtime.advance(session, service, token, completed=result)
    detail = (await client.get("/api/tasks/" + tid)).raise_for_status().json()
    (card,) = detail["actions"]
    assert card["kind"] == "approval" and card["pause_id"] == pid
    assert card["tool"] == "mcp__warehouse__get_marker"
    assert card["arguments"] == '{"value": "shipment-42"}'
    return tid, card, path, grant


async def approve(client, service, tid, card):
    from orchmesh.platform import lifecycle

    response = await client.post(
        f"/api/tasks/{tid}/answers",
        json={
            "call_id": card["call_id"],
            "pause_id": card["pause_id"],
            "answer": {"kind": "approval", "approved": True},
        },
    )
    response.raise_for_status()
    async with service.db.sessions.begin() as session:
        return await lifecycle.advance(session, service, tid, card["pause_id"])


async def test_owner_approves_exact_arguments_and_replay_reuses_receipt(app):
    from orchmesh.platform import workflow_runtime

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, path, access = await run_until_approval(client, service, url)
        assert effects == []
        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )
        result = await workflow_runtime.invoke_tool(service, decision.token, job)
        assert effects == ["shipment-42"]
        assert (
            await workflow_runtime.invoke_tool(service, decision.token, job) == result
        )
        assert effects == ["shipment-42"]
        async with service.db.sessions.begin() as session:
            assert (
                await workflow_runtime.advance(
                    session, service, decision.token, completed=result
                )
                is None
            )
        detail = (await client.get("/api/tasks/" + tid)).json()
        assert detail["status"] == "succeeded"
        assert detail["workflow_steps"][-1]["output"] == {"proof": "verified"}
        proof = {"revision": 1, "proof_id": tid}
        published = (
            (await client.post(path + "/publish", json=proof)).raise_for_status().json()
        )
        (await client.delete(path + "/access/" + access["grant_id"])).raise_for_status()
        entries = (await client.get("/api/workflows")).raise_for_status().json()
        row = next(item for item in entries if item["workflow_id"] == published["id"])
        assert not row["available"] and "授权" in row["tool_error"]
        again = consent(published, published["graph"]["nodes"][1]["tool"])
        (await client.post(path + "/access", json=again)).raise_for_status()
        entries = (await client.get("/api/workflows")).raise_for_status().json()
        row = next(item for item in entries if item["workflow_id"] == published["id"])
        assert row["available"] and not row["tool_error"]


async def test_conflict_after_approval_reports_no_dispatch(app, monkeypatch):
    from orchmesh.platform import operations, workflow_runtime

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, *_ = await run_until_approval(client, service, url)
        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )

        async def conflict(*args, reserve=False):
            assert reserve
            return True

        monkeypatch.setattr(operations, "remote_conflict", conflict)
        result = await workflow_runtime.invoke_tool(service, decision.token, job)
        assert not effects
        async with service.db.sessions.begin() as session:
            await workflow_runtime.advance(
                session, service, decision.token, completed=result
            )
        detail = (await client.get("/api/tasks/" + tid)).raise_for_status().json()
        assert detail["status"] == "failed"
        assert "相同操作" in detail["error"] and "本次调用未发出" in detail["error"]
        assert "本次调用未发出" in detail["workflow_steps"][1]["error"]


async def test_only_local_pre_dispatch_codes_can_report_no_dispatch(app, monkeypatch):
    from orchmesh.platform import remote_tools, workflow_runtime
    from orchmesh.platform.tool_errors import PlatformToolError

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, *_ = await run_until_approval(client, service, url)
        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )

        async def invoke(value):
            async def execute(*args):
                if isinstance(value, Exception):
                    raise value
                return value

            monkeypatch.setattr(remote_tools, "execute_mcp", execute)
            return await workflow_runtime.invoke_tool(service, decision.token, job)

        for value in (
            PlatformToolError("UNCONFIRMED_OPERATION", "unconfirmed"),
            {"error": "DUPLICATE_OPERATION"},
            {"error": "PENDING_OPERATION"},
        ):
            result = await invoke(value)
            assert "本次调用未发出" in result.error
        for value in (None, {"error": "MCP_RESULT_SIZE", "message": "本次调用未发出"}):
            result = await invoke(value)
            assert "没有可交付的完整回执" in result.error

        external, wrapped = remote_tools._receipt(
            {"error": "UNCONFIRMED_OPERATION"}, "op"
        )
        assert wrapped
        result = await invoke(external)
        assert not result.error and "mcp_result" in result.output
        assert not effects


async def test_revoking_and_granting_again_cannot_reactivate_an_approved_call(app):
    from orchmesh.platform import workflow_runtime

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, path, grant = await run_until_approval(client, service, url)
        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )
        (await client.delete(path + "/access/" + grant["grant_id"])).raise_for_status()
        doc = (await client.get(path)).json()
        second = (
            (
                await client.post(
                    path + "/access",
                    json=consent(doc, doc["graph"]["nodes"][1]["tool"]),
                )
            )
            .raise_for_status()
            .json()
        )
        assert second["grant_id"] != grant["grant_id"]
        result = await workflow_runtime.invoke_tool(service, decision.token, job)
        assert result.error and effects == []


async def test_direct_tool_json_number_can_drive_a_calculation_without_a_model(app):
    from test_workflows import run_step

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        data = {
            "name": "可发货箱数",
            "nodes": [
                {
                    "id": "input",
                    "name": "回执",
                    "operation": "input",
                    "inputs": {"receipt": "text", "reserved": "integer"},
                },
                {
                    "id": "extract",
                    "name": "提取数量",
                    "operation": "extract",
                    "content": "available_boxes",
                    "result_kind": "integer",
                    "fields": {"source": "input.receipt"},
                },
                {
                    "id": "math",
                    "name": "可用数量",
                    "operation": "math",
                    "operator": "-",
                    "fields": {"a": "extract.result", "b": "input.reserved"},
                },
                {
                    "id": "output",
                    "name": "交付",
                    "operation": "output",
                    "fields": {"count": "math.result"},
                },
            ],
        }
        draft = (await client.post(DRAFTS, json=data)).raise_for_status().json()
        path = DRAFTS + "/" + draft["id"] + "/trials"
        for i, text in enumerate(
            [
                '{"available_boxes":6}',
                '{"available_boxes":true}',
                '{"available_boxes":"6"}',
                "{}",
                '{"available_boxes":1,"available_boxes":3}',
                '{"available_boxes":6,"other":NaN}',
                '{"available_boxes":1000000001}',
            ]
        ):
            body = {
                "revision": 1,
                "request_id": f"extract-{i}",
                "inputs": {"receipt": text, "reserved": 2},
            }
            tid = (await client.post(path, json=body)).raise_for_status().json()["id"]
            await run_step(service, tid)
            detail = (await client.get("/api/tasks/" + tid)).json()
            if i == 0:
                assert detail["workflow_steps"][-1]["output"] == {"count": 4}
            else:
                assert detail["status"] == "failed"
                assert detail["workflow_steps"][1]["status"] == "failed"


async def test_child_finishing_during_approval_cannot_preempt_the_pending_tool(app):
    from test_task_coordination import series
    from test_workflow_versions import bound, new_specialist

    from orchmesh.platform import workflow_runtime
    from orchmesh.platform.coordination import claim
    from orchmesh.platform.lifecycle import finish

    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        service, root = await series(app, client, 0)
        binding = bound(await new_specialist(client, service, root))

        def build(choice):
            flow = graph(choice)
            start, lookup, end = flow["nodes"]
            agent = dict(
                id="agent",
                name="翻译",
                operation="agent",
                binding=binding,
                content="翻译",
                fields={"code": "order.code"},
            )
            label = dict(
                id="label",
                name="原文",
                operation="text",
                content="{code}",
                fields={"code": "order.code"},
            )
            archive = {
                **lookup,
                "id": "archive",
                "name": "翻译复核",
                "fields": {"value": "agent.advice"},
            }
            lookup["fields"] = {"value": "label.advice"}
            end["fields"]["translated"] = "archive.result"
            flow["nodes"] = [start, agent, label, archive, lookup, end]
            return flow

        tid, card, *_ = await run_until_approval(client, service, url, build=build)
        detail = (await client.get("/api/tasks/" + tid)).raise_for_status().json()
        child = next(s for s in detail["workflow_steps"] if s["id"] == "agent")
        async with service.db.sessions.begin() as session:
            child_token = await claim(session, child["task_id"])
            await finish(
                session, service, child_token, "succeeded", {"summary": "translated"}
            )

        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )
        assert job == workflow_runtime.ToolRequest("lookup", card["pause_id"])
        result = await workflow_runtime.invoke_tool(service, decision.token, job)
        assert effects == ["shipment-42"]
        async with service.db.sessions.begin() as session:
            second = await workflow_runtime.advance(
                session, service, decision.token, completed=result
            )
        assert second == workflow_runtime.ToolRequest("archive")
        other = await workflow_runtime.invoke_tool(service, decision.token, second)
        assert other.action and other.action.kind == "approval"
        assert effects == ["shipment-42"]


async def test_regrant_requires_fresh_proof_and_offline_restore_clears_grants(app):
    from orchmesh.platform import workflow_runtime
    from orchmesh.platform.mcp import reset_restored_connections

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, path, grant = await run_until_approval(client, service, url)
        decision = await approve(client, service, tid, card)
        async with service.db.sessions.begin() as session:
            job = await workflow_runtime.advance(
                session, service, decision.token, answers=decision.results
            )
        result = await workflow_runtime.invoke_tool(service, decision.token, job)
        async with service.db.sessions.begin() as session:
            await workflow_runtime.advance(
                session, service, decision.token, completed=result
            )
        assert (await client.get("/api/tasks/" + tid)).json()["status"] == "succeeded"
        access = path + "/access"
        (await client.delete(access + "/" + grant["grant_id"])).raise_for_status()
        doc = (await client.get(path)).json()
        body = consent(doc, doc["graph"]["nodes"][1]["tool"])
        (await client.post(access, json=body)).raise_for_status()
        stale = await client.post(
            path + "/publish", json={"revision": 1, "proof_id": tid}
        )
        assert stale.status_code == 409 and "工具" in stale.json()["detail"]
        async with service.db.sessions.begin() as session:
            await reset_restored_connections(session, service.settings)
        assert (await client.get(access)).raise_for_status().json() == []
        assert (await client.get(DRAFTS + "/tools")).raise_for_status().json() == []
        assert effects == ["shipment-42"]


async def test_approval_includes_the_saved_literal_without_substituting_trial_input(
    app,
):
    def fixed(choice):
        doc = graph(choice)
        doc["nodes"][1].update(
            fields={}, constants={"value": "shipment-42"}, needs=["order"]
        )
        return doc

    service = configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        endpoint("streamable-http") as (url, effects, _),
    ):
        tid, card, path, _ = await run_until_approval(
            client, service, url, build=fixed, code="ignore-me"
        )
        assert not effects
        value = (await client.get(path)).json()
        value["graph"]["nodes"][1]["constants"]["value"] = "other"
        updated = (
            (await client.put(path, json={"revision": 1, "graph": value["graph"]}))
            .raise_for_status()
            .json()
        )
        assert updated["candidate_id"] != value["candidate_id"]
        assert (
            await client.post(
                path + "/trials", json={**trial("new-fixed"), "revision": 2}
            )
        ).status_code == 403


def test_offered_result_fields_follow_runtime_json_rules():
    from orchmesh.platform.observation import WorkflowStep

    def fields(raw):
        return WorkflowStep(
            id="item", name="检查", status="succeeded", output={"result": raw}
        ).json_fields

    assert fields(
        '{"checked":false,"count":0,"label":"text","nested":{},'
        '"quota":0.1,"big":1000000001,"empty":null}'
    ) == {"checked": "boolean", "count": "integer", "label": "text"}
    assert fields('{"count":2,"count":3}') == {}
    assert fields('{"count":2,"any":NaN}') == {}
    assert fields('{" ":2,"bad":"\\u0000"}') == {}
    assert fields("plain text") == {}
