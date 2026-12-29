"""Subflow references, dispatch, typed output, authority and replay."""

from contextlib import aclosing

from conftest import authenticated
from test_task_coordination import series
from test_workflow_studio import DRAFTS, graph
from test_workflow_versions import post
from test_workflows import resume_flow, run_step, tool


async def publish(client, service, doc):
    path = DRAFTS + "/" + doc["id"]
    trial = await post(
        client,
        path + "/trials",
        revision=doc["revision"],
        request_id=doc["candidate_id"],
        inputs={"price": 7, "count": 5},
    )
    await run_step(service, trial["id"])
    return await post(
        client, path + "/publish", revision=doc["revision"], proof_id=trial["id"]
    )


def outer(ref):
    g = graph()
    g["name"] = "报价单"
    g["nodes"][1] = {
        "id": "cost",
        "operation": "subflow",
        "name": "计算成本",
        "subflow": ref,
        "fields": {"price": "order.price", "count": "order.count"},
    }
    g["nodes"][2]["fields"] = {"estimate": "cost.total"}
    return g


async def child_id(client, tid):
    steps = (await client.get("/api/tasks/" + tid)).json()["workflow_steps"]
    return next(s["task_id"] for s in steps if s["id"] == "cost")


async def test_subflow_pinned_in_parent_trial_dispatch_and_unpublish(app):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, client, 0)
        sub = await publish(client, service, await post(client, DRAFTS, **graph()))
        doc = await post(client, DRAFTS, **graph())
        path = DRAFTS + "/" + doc["id"]
        resources = (await client.get(path + "/resources")).json()
        ref = next(r for r in resources["subflows"] if r["workflow_id"] == sub["id"])
        assert ref["inputs"] == {"price": "quantity", "count": "quantity"}
        assert ref["outputs"] == {"total": "integer"}
        assert ref["version_id"] == sub["current_version"]
        body = {
            "inputs": {"price": 7, "count": 6},
            "revision": 1,
            "request_id": "nested",
        }
        foreign = await post(other, DRAFTS, **outer(ref))
        assert (
            await other.post(DRAFTS + "/" + foreign["id"] + "/trials", json=body)
        ).status_code == 409
        forged = await post(
            client, DRAFTS, **outer({**ref, "outputs": {"total": "text"}})
        )
        assert (
            await client.post(DRAFTS + "/" + forged["id"] + "/trials", json=body)
        ).status_code == 409
        parent = await post(client, DRAFTS, **outer(ref))
        path = DRAFTS + "/" + parent["id"]
        trial = await post(client, path + "/trials", **body)
        tid = trial["id"]
        pid = await run_step(service, tid)
        child = await child_id(client, tid)
        assert (await post(client, path + "/trials", **body))["id"] == tid
        assert await child_id(client, tid) == child
        info = (await client.get("/api/tasks/" + child)).json()
        assert (
            info["kind"] == "child"
            and info["root_id"] == tid
            and info["parent_id"] == tid
        )
        assert info["version_id"] == ref["version_id"]
        await run_step(service, child)
        assert await resume_flow(service, tid, pid) is None
        result = (await client.get("/api/tasks/" + tid)).json()
        assert result["workflow_steps"][-1]["output"] == {"estimate": 42}
        live = await post(client, path + "/publish", revision=1, proof_id=tid)
        request = {
            "workflow_id": live["id"],
            "version_id": live["current_version"],
            "inputs": body["inputs"],
        }
        job = await tool(service, root, "start_background_workflow", request, "quote")
        # Updating the reusable workflow must not retarget an admitted order.
        inner = DRAFTS + "/" + sub["id"]
        changed = graph()
        changed["nodes"][1]["operator"] = "+"
        revision = (
            await client.put(
                inner, json={"graph": changed, "revision": sub["revision"]}
            )
        ).json()
        updated = await publish(client, service, revision)
        assert updated["current_version"] != sub["current_version"]
        another = await tool(
            service, root, "start_background_workflow", request, "quote2"
        )
        await post(client, inner + "/unpublish", revision=updated["revision"])
        assert not (
            await tool(service, root, "discover_workflows", {"query": "报价单"}, "gone")
        )["workflows"]
        for item in (job, another):
            tid = item["task_id"]
            pid = await run_step(service, tid)
            await run_step(service, await child_id(client, tid))
            assert await resume_flow(service, tid, pid) is None
            assert (await client.get("/api/tasks/" + tid)).json()["workflow_steps"][-1][
                "output"
            ] == {"estimate": 42}


async def test_indirect_cycle_is_hidden_and_cannot_be_imported(app):
    async with aclosing(await authenticated(app)) as client:
        service, _ = await series(app, client, 0)
        sub = await publish(client, service, await post(client, DRAFTS, **graph()))
        parent = await post(client, DRAFTS, **graph())
        path = DRAFTS + "/" + parent["id"]

        async def references(base):
            rows = (await client.get(base + "/resources")).json()["subflows"]
            return {r["workflow_id"]: r for r in rows}

        ref = (await references(path))[sub["id"]]
        saved = await client.put(path, json={"revision": 1, "graph": outer(ref)})
        body = {
            "inputs": {"price": 7, "count": 6},
            "revision": saved.json()["revision"],
            "request_id": "parent",
        }
        trial = await post(client, path + "/trials", **body)
        tid = trial["id"]
        pid = await run_step(service, tid)
        await run_step(service, await child_id(client, tid))
        await resume_flow(service, tid, pid)
        await post(client, path + "/publish", revision=body["revision"], proof_id=tid)
        inner = DRAFTS + "/" + sub["id"]
        assert parent["id"] not in await references(inner)
        blank = await post(client, DRAFTS, **graph())
        parent_ref = (await references(DRAFTS + "/" + blank["id"]))[parent["id"]]
        loop = outer(parent_ref)
        loop["nodes"][-1]["fields"] = {"total": "cost.estimate"}
        saved = await client.put(
            inner, json={"revision": sub["revision"], "graph": loop}
        )
        res = await client.post(
            inner + "/trials",
            json={**body, "request_id": "loop", "revision": saved.json()["revision"]},
        )
        assert res.status_code == 422 and "间接引用" in res.text


async def test_packing_subflow_alone_is_not_a_publication_proof(app):
    async with aclosing(await authenticated(app)) as client:
        service, _ = await series(app, client, 0)
        doc = await post(client, DRAFTS, **graph())
        path = DRAFTS + "/" + doc["id"]
        (packing,) = (await client.get(path + "/resources")).json()["subflows"]
        g = outer(packing)
        g["nodes"][1]["fields"] = {"cups": "order.count", "capacity": "order.price"}
        g["nodes"][2]["fields"] = {k: "cost." + k for k in packing["outputs"]}
        saved = await client.put(path, json={"revision": 1, "graph": g})
        rev = saved.json()["revision"]
        for single in (True, False):
            args = (
                {
                    "scope": "only",
                    "target": "cost",
                    "inputs": {"cups": 38, "capacity": 9},
                }
                if single
                else {"inputs": {"count": 38, "price": 9}}
            )
            trial = await post(
                client,
                path + "/trials",
                revision=rev,
                request_id="pack-" + str(single),
                **args,
            )
            tid = trial["id"]
            pid = await run_step(service, tid)
            await run_step(service, await child_id(client, tid))
            await resume_flow(service, tid, pid)
            data = (await client.get("/api/tasks/" + tid)).json()
            assert data["workflow_steps"][-1]["output"] == {
                "boxes": 5,
                "last_box_cups": 2,
                "empty_slots": 7,
            }
            result = await client.post(
                path + "/publish", json={"revision": rev, "proof_id": tid}
            )
            assert result.status_code == (409 if single else 200)


async def test_repeated_calls_count_separately_towards_plan_limit(app):
    async with aclosing(await authenticated(app)) as client:
        service, _ = await series(app, client, 0)
        doc = await post(client, DRAFTS, **graph())
        path = DRAFTS + "/" + doc["id"]
        (packing,) = (await client.get(path + "/resources")).json()["subflows"]
        data = graph()
        first, _, last = data["nodes"]
        calls = [
            {
                "id": f"check{i}",
                "name": f"核算{i}",
                "operation": "subflow",
                "subflow": packing,
                "fields": {"cups": "order.count", "capacity": "order.price"},
            }
            for i in range(16)
        ]
        last["fields"] = {n["id"]: n["id"] + ".boxes" for n in calls}
        data["nodes"] = [first, *calls, last]
        saved = await client.put(path, json={"revision": 1, "graph": data})
        result = await client.post(
            path + "/trials",
            json={
                "revision": saved.json()["revision"],
                "request_id": "big",
                "inputs": {"price": 2, "count": 10},
            },
        )
        assert result.status_code == 422 and "64" in result.text
        # A single-node trial admits only the selected call.
        trial = await post(
            client,
            path + "/trials",
            revision=saved.json()["revision"],
            request_id="small",
            scope="only",
            target="check0",
            inputs={"capacity": 2, "cups": 10},
        )
        pid = await run_step(service, trial["id"])
        data = (await client.get("/api/tasks/" + trial["id"])).json()
        (step,) = data["workflow_steps"]
        await run_step(service, step["task_id"])
        await resume_flow(service, trial["id"], pid)
        assert (await client.get("/api/tasks/" + trial["id"])).json()[
            "status"
        ] == "succeeded"
