"""Author-visible workflow lifecycle via HTTP and the real dispatch entry points."""

from contextlib import aclosing

from conftest import authenticated
from test_task_coordination import configure, series, start
from test_workflows import run_step, tool

from orchmesh.platform.turn import prepare
from orchmesh.storage import Task

DRAFTS = "/api/workflows/drafts"


def graph():
    return {
        "name": "成本计算",
        "description": "计算总价",
        "nodes": [
            {
                "id": "order",
                "name": "订单",
                "operation": "input",
                "inputs": {"price": "quantity", "count": "quantity"},
            },
            {
                "id": "multiply",
                "name": "相乘",
                "operation": "math",
                "operator": "*",
                "fields": {"a": "order.price", "b": "order.count"},
            },
            {
                "id": "delivery",
                "name": "总价",
                "operation": "output",
                "fields": {"total": "multiply.result"},
            },
        ],
    }


async def create(client):
    response = await client.post(DRAFTS, json=graph())
    assert response.status_code == 201, response.text
    return DRAFTS + "/" + response.json()["id"]


async def test_draft_is_private_survives_reload_and_rejects_stale_edits(app):
    configure(app)
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        path = await create(client)
        assert (await other.get(path)).status_code == 404
        assert (await other.get(DRAFTS)).json() == []
        assert (await client.get(path)).json()["revision"] == 1
        update = {"revision": 1, "graph": {**graph(), "name": "材料成本"}}
        assert (await other.put(path, json=update)).status_code == 404
        assert (await client.put(path, json=update)).json()["revision"] == 2
        assert (await client.put(path, json=update)).status_code == 409
        assert (await client.get(DRAFTS)).json()[0]["name"] == "材料成本"
        assert all(
            r["name"] != "材料成本" for r in (await client.get("/api/workflows")).json()
        )


async def test_only_owner_gets_business_discovery_hint_while_published(app):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, client, 0)
        _, stranger = await series(app, other, 0)

        async def hinted(token):
            async with service.db.sessions.begin() as session:
                task = await session.get(Task, token.task_id)
                turn = await prepare(session, task, token)
            for text in ("成本计算", "计算总价"):
                assert text not in turn.instructions + turn.material
            return "has_published_workflows" in turn.material

        path = await create(client)
        assert not await hinted(root)
        trial = await client.post(
            path + "/trials",
            json={
                "revision": 1,
                "request_id": "sample",
                "inputs": {"price": 2, "count": 3},
            },
        )
        tid = trial.raise_for_status().json()["id"]
        await run_step(service, tid)
        release = await client.post(
            path + "/publish", json={"revision": 1, "proof_id": tid}
        )
        revision = release.raise_for_status().json()["revision"]
        assert await hinted(root)
        assert not await hinted(stranger)
        from test_capabilities import seed_skill

        async with service.db.sessions.begin() as session:
            task = await session.get(Task, root.task_id)
            seed_skill(session, task.owner_id, "order-check")
        cid = (await client.post("/api/conversations")).json()["id"]
        picked = await start(
            service, task.owner_id, cid, "picked", prompt="/order-check 查订单"
        )
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, picked.task_id)
            turn = await prepare(session, task, picked)
            assert "order-check" in turn.material
            assert "unrequested body" not in turn.instructions + turn.material
        removed = await client.post(path + "/unpublish", json={"revision": revision})
        removed.raise_for_status()
        assert not await hinted(root)


async def test_trial_freezes_candidate_and_only_whole_can_publish(app):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, client, 0)
        path = await create(client)
        body = {
            "revision": 1,
            "request_id": "trial-a",
            "scope": "only",
            "target": "multiply",
            "inputs": {"a": 3, "b": 9},
        }
        assert (await other.post(path + "/trials", json=body)).status_code == 404
        first = (
            (await client.post(path + "/trials", json=body)).raise_for_status().json()
        )
        assert (await client.post(path + "/trials", json=body)).json() == first
        assert (
            await client.post(
                path + "/trials", json={**body, "inputs": {"a": 4, "b": 2}}
            )
        ).status_code == 409
        await run_step(service, first["id"])
        assert len((await client.get("/api/conversations")).json()) == 1
        proof = {"revision": 1, "proof_id": first["id"]}
        assert (await client.post(path + "/publish", json=proof)).status_code == 409
        whole = {
            "revision": 1,
            "request_id": "trial-b",
            "inputs": {"price": 19, "count": 3},
        }
        trial = (
            (await client.post(path + "/trials", json=whole)).raise_for_status().json()
        )
        assert (
            await client.post(
                path + "/publish", json={**proof, "proof_id": trial["id"]}
            )
        ).status_code == 409
        await run_step(service, trial["id"])
        logs = (await client.get(path + "/trials")).json()
        assert logs[0]["status"] == "succeeded" and logs[1]["scope"] == "only"
        assert (await other.get(path + "/trials")).status_code == 404
        proof["proof_id"] = trial["id"]
        assert (await other.post(path + "/publish", json=proof)).status_code == 404
        released = (
            (await client.post(path + "/publish", json=proof)).raise_for_status().json()
        )
        assert released["current_version"] == trial["candidate_id"]
        page = await tool(service, root, "discover_workflows", {"query": "成本计算"})
        (item,) = page["workflows"]
        assert item["workflow_id"] == released["id"]
        assert set(item["inputs"]["required"]) == {"price", "count"}
        job = await tool(
            service,
            root,
            "start_background_workflow",
            {
                "workflow_id": item["workflow_id"],
                "version_id": item["version_id"],
                "inputs": {"price": 13, "count": 9},
            },
            "sale",
        )
        assert (
            await client.post(
                path + "/unpublish", json={"revision": released["revision"]}
            )
        ).is_success
        assert not (
            await tool(
                service, root, "discover_workflows", {"query": "成本计算"}, "after"
            )
        )["workflows"]
        await run_step(service, job["task_id"])
        detail = (await client.get("/api/tasks/" + job["task_id"])).json()
        assert detail["workflow_steps"][-1]["output"] == {"total": 117}
        history = (await client.get(path + "/versions")).json()
        assert history[0]["graph"]["name"] == "成本计算" and not history[0]["current"]


async def test_trial_request_key_is_shared_across_workflows(app):
    configure(app)
    async with aclosing(await authenticated(app)) as client:
        a = await create(client)
        b = await create(client)
        body = {"revision": 1, "request_id": "once", "inputs": {"price": 2, "count": 3}}
        assert (await client.post(a + "/trials", json=body)).status_code == 202
        assert (await client.post(b + "/trials", json=body)).status_code == 409
        assert (await client.get(b + "/trials")).json() == []


async def test_trial_replay_distinguishes_boolean_and_integer(app):
    configure(app)
    async with aclosing(await authenticated(app)) as client:
        path = await create(client) + "/trials"
        body = {"revision": 1, "request_id": "one", "inputs": {"price": 9, "count": 1}}
        assert (await client.post(path, json=body)).status_code == 202
        body["inputs"] = {"count": True, "price": 9}
        assert (await client.post(path, json=body)).status_code == 409
        assert len((await client.get(path)).json()) == 1


async def test_publish_keeps_layout_saved_after_whole_trial(app):
    async with aclosing(await authenticated(app)) as client:
        service, _ = await series(app, client, 0)
        path = await create(client)
        body = {"revision": 1, "request_id": "try", "inputs": {"price": 9, "count": 1}}
        trial = (
            (await client.post(path + "/trials", json=body)).raise_for_status().json()
        )
        await run_step(service, trial["id"])
        flow = graph()
        flow["nodes"][1].update(x=320, y=75, collapsed=True)
        flow["nodes"].append({"id": "tip", "operation": "note", "name": "核对单价"})
        saved = await client.put(path, json={"revision": 1, "graph": flow})
        doc = saved.raise_for_status().json()
        assert doc["candidate_id"] == trial["candidate_id"]
        proof = {"revision": doc["revision"], "proof_id": trial["id"]}
        (await client.post(path + "/publish", json=proof)).raise_for_status()
        history = (await client.get(path + "/versions")).raise_for_status().json()
        assert history[0]["graph"] == doc["graph"]


async def test_unsupported_saved_node_does_not_break_other_drafts(app):
    from orchmesh.storage import WorkflowDraft

    async with aclosing(await authenticated(app)) as client:
        path = await create(client)
        async with app.state.db.sessions.begin() as session:
            row = await session.get(WorkflowDraft, path.rsplit("/", 1)[-1])
            invalid = graph()
            invalid["nodes"][1]["operation"] = "unsupported"
            row.graph = invalid
        assert (await client.get(path)).status_code == 409
        other = await create(client)
        assert (await client.get(other)).status_code == 200
        assert len((await client.get(DRAFTS)).json()) == 2


async def test_owner_can_retire_a_workflow_with_unsupported_nodes(app):
    from orchmesh.storage import WorkflowDraft, WorkflowVersion

    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, _ = await series(app, client, 0)
        path = await create(client)
        trial = await client.post(
            path + "/trials",
            json={
                "revision": 1,
                "request_id": "before-upgrade",
                "inputs": {"price": 3, "count": 2},
            },
        )
        tid = trial.raise_for_status().json()["id"]
        await run_step(service, tid)
        live = (
            (
                await client.post(
                    path + "/publish", json={"revision": 1, "proof_id": tid}
                )
            )
            .raise_for_status()
            .json()
        )
        async with app.state.db.sessions.begin() as session:
            row = await session.get(WorkflowDraft, live["id"])
            version = await session.get(WorkflowVersion, live["current_version"])
            incompatible = graph()
            incompatible["nodes"][1]["operation"] = "unsupported"
            row.graph = incompatible
            version.definition = {**version.definition, "graph": incompatible}
        assert (await client.get(path)).status_code == 409
        revision = {"revision": live["revision"]}
        for action in ("/unpublish", "/archive"):
            assert (await other.post(path + action, json=revision)).status_code == 404
        assert (await client.post(path + "/archive", json=revision)).status_code == 409
        retired = (
            (await client.post(path + "/unpublish", json=revision))
            .raise_for_status()
            .json()
        )
        assert retired["current_version"] is None
        assert (await client.post(path + "/archive", json=revision)).status_code == 409
        archived = (
            (
                await client.post(
                    path + "/archive", json={"revision": retired["revision"]}
                )
            )
            .raise_for_status()
            .json()
        )
        assert archived["archived"]
        assert (await client.get(DRAFTS)).json()[0]["archived"]
        assert (await client.get(path + "/trials")).json()[0]["id"] == tid


async def test_old_trial_requires_new_whole_run_before_publishing(app):
    from orchmesh.storage import TaskInput

    async with aclosing(await authenticated(app)) as client:
        service, _ = await series(app, client, 0)
        path = await create(client)

        async def run(key):
            response = await client.post(
                path + "/trials",
                json={
                    "revision": 1,
                    "request_id": key,
                    "inputs": {"price": 3, "count": 2},
                },
            )
            tid = response.raise_for_status().json()["id"]
            await run_step(service, tid)
            return {"revision": 1, "proof_id": tid}

        old = await run("before-upgrade")
        async with app.state.db.sessions.begin() as session:
            inputs = await session.get(TaskInput, old["proof_id"])
            spec = inputs.execution_spec
            inputs.execution_spec = {
                **spec,
                "workflow": {**spec["workflow"], "format_version": 1},
            }
        assert (await client.get(path + "/trials")).json()[0]["current_format"] is False
        rejected = await client.post(path + "/publish", json=old)
        assert rejected.status_code == 409
        assert "重新试跑" in rejected.json()["detail"]
        assert (await client.get(path + "/versions")).json() == []
        current = await run("after-upgrade")
        assert (await client.post(path + "/publish", json=current)).status_code == 200
        assert (await client.get(path + "/versions")).json()[0]["proof_id"] == current[
            "proof_id"
        ]
