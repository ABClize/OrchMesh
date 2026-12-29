"""A published workflow pins only the agent versions its author proved."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from test_agent_mcp import publish_trial, trial_proof
from test_platform import DEFINITION
from test_task_coordination import series
from test_workflow_studio import DRAFTS
from test_workflows import resume_flow, run_step, tool

from orchmesh.platform.coordination import claim
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.tool_errors import PlatformToolError


def flow(binding):
    return {
        "name": "合同翻译",
        "nodes": [
            {
                "id": "start",
                "name": "合同",
                "operation": "input",
                "inputs": {"title": "text"},
            },
            {
                "id": "translate",
                "name": "翻译",
                "operation": "agent",
                "binding": binding,
                "content": "翻译合同标题",
                "fields": {"title": "start.title"},
            },
            {
                "id": "end",
                "name": "返回",
                "operation": "output",
                "fields": {"translation": "translate.advice"},
            },
        ],
    }


async def post(client, path, **body):
    return (await client.post(path, json=body)).raise_for_status().json()


async def new_specialist(client, service, root):
    agent = await post(client, "/api/agents", **DEFINITION)
    return await publish_trial(client, service, root.owner, agent["id"])


def bound(agent):
    return {"agent_id": agent["id"], "version_id": agent["published_version"]}


async def revise_specialist(client, agent):
    path = "/api/agents/" + agent["id"]
    updated = {
        **DEFINITION,
        "instructions": "改用新版术语表。",
        "expected_revision": agent["revision"],
    }
    (await client.put(path, json=updated)).raise_for_status()


async def complete(client, service, tid, agent):
    pid = await run_step(service, tid)
    task = (await client.get("/api/tasks/" + tid)).raise_for_status().json()
    step = next(n for n in task["workflow_steps"] if n["id"] == "translate")
    child = (
        (await client.get("/api/tasks/" + step["task_id"])).raise_for_status().json()
    )
    assert child["version_id"] == agent["published_version"]
    async with service.db.sessions.begin() as session:
        token = await claim(session, child["id"])
        await finish(session, service, token, "succeeded", {"summary": "Agreement"})
    assert await resume_flow(service, tid, pid) is None
    done = (await client.get("/api/tasks/" + tid)).raise_for_status().json()
    assert done["status"] == "succeeded" and "Agreement" in done["result"]


def order(draft):
    return {
        "workflow_id": draft["id"],
        "version_id": draft["current_version"],
        "inputs": {"title": "合同"},
    }


async def proof(client, service, draft, agent):
    trial = await post(
        client,
        f"{DRAFTS}/{draft['id']}/trials",
        revision=draft["revision"],
        request_id=draft["candidate_id"],
        inputs={"title": "合同"},
    )
    await complete(client, service, trial["id"], agent)
    return trial["id"]


async def test_rebinding_requires_new_proof_and_retains_previously_published_agent(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        old = await new_specialist(client, service, root)
        draft = await post(client, DRAFTS, **flow(bound(old)))
        path = f"{DRAFTS}/{draft['id']}"
        first = await proof(client, service, draft, old)
        live = await post(
            client, path + "/publish", revision=draft["revision"], proof_id=first
        )
        await revise_specialist(client, old)
        new = await publish_trial(client, service, root.owner, old["id"])
        assert new["published_version"] != old["published_version"]

        dispatch = "start_background_workflow"
        queued = await tool(service, root, dispatch, order(live), "old-order")
        rebind = {"revision": live["revision"], "graph": flow(bound(new))}
        changed = (await client.put(path, json=rebind)).raise_for_status().json()
        assert changed["current_version"] == live["current_version"]
        assert changed["candidate_id"] != live["current_version"]
        stale = {"revision": changed["revision"], "proof_id": first}
        assert (await client.post(path + "/publish", json=stale)).status_code == 409
        second = await proof(client, service, changed, new)
        latest = await post(
            client, path + "/publish", revision=changed["revision"], proof_id=second
        )
        assert latest["current_version"] == changed["candidate_id"]
        await complete(client, service, queued["task_id"], old)
        with pytest.raises(PlatformToolError):
            await tool(service, root, dispatch, order(live), "old-version")
        updated = await tool(service, root, dispatch, order(latest), "new-order")
        await complete(client, service, updated["task_id"], new)

        history = (await client.get(path + "/versions")).raise_for_status().json()
        assert [v["proof_id"] for v in history] == [second, first]
        assert history[1]["graph"]["nodes"][1]["binding"] == bound(old)
        restore = {
            "graph": history[1]["graph"],
            "revision": latest["revision"],
            "reset": True,
        }
        restored = (await client.put(path, json=restore)).raise_for_status().json()
        assert restored["candidate_id"] != live["current_version"]
        assert await proof(client, service, restored, old) != first

        # A separate workflow can't claim that this historic version was its own.
        clone = await post(client, DRAFTS, **history[1]["graph"])
        trial = {"revision": 1, "request_id": "clone", "inputs": {"title": "合同"}}
        assert (
            await client.post(f"{DRAFTS}/{clone['id']}/trials", json=trial)
        ).status_code == 409


async def test_unpublished_agent_candidate_never_becomes_a_workflow_binding_by_guessing(
    app,
):
    async with (
        aclosing(await authenticated(app)) as author,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, author, 0)
        agent = await new_specialist(author, service, root)
        await revise_specialist(author, agent)
        await trial_proof(author, service, root.owner, agent["id"])
        current = (await author.get("/api/agents/" + agent["id"])).json()
        hidden = current["candidate_version"]
        assert hidden and hidden != agent["published_version"]
        for client in (author, other):
            document = await post(
                client, DRAFTS, **flow({**bound(agent), "version_id": hidden})
            )
            path = f"{DRAFTS}/{document['id']}/trials"
            for scope in ("only", "until", "whole"):
                payload = {
                    "revision": 1,
                    "request_id": "guess-" + scope,
                    "scope": scope,
                    "target": "translate" if scope != "whole" else None,
                    "inputs": {"title": "合同"},
                }
                response = await client.post(path, json=payload)
                assert response.status_code == 409 and hidden not in response.text
            assert (await client.get(path)).json() == []


async def test_forged_and_foreign_proofs_cannot_publish_or_run_another_workflow(app):
    async with (
        aclosing(await authenticated(app)) as owner,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, owner, 0)
        agent = await new_specialist(owner, service, root)
        draft = await post(owner, DRAFTS, **flow(bound(agent)))
        path = f"{DRAFTS}/{draft['id']}"
        accepted = await proof(owner, service, draft, agent)
        other_draft = await post(other, DRAFTS, **flow(bound(agent)))
        foreign = f"{DRAFTS}/{other_draft['id']}"
        proposal = {"revision": 1, "proof_id": accepted}
        assert (await other.post(path + "/publish", json=proposal)).status_code == 404
        assert (
            await other.post(foreign + "/publish", json=proposal)
        ).status_code == 409
        assert (await other.get(path + "/versions")).status_code == 404
        assert (await other.get("/api/tasks/" + accepted)).status_code == 404
        assert (
            await owner.post(
                path + "/publish", json={**proposal, "graph": flow(bound(agent))}
            )
        ).status_code == 422
        assert (
            await owner.post(
                path + "/publish", json={**proposal, "proof_id": draft["candidate_id"]}
            )
        ).status_code == 409
        live = await post(owner, path + "/publish", **proposal)
        _, stranger = await series(app, other, 0)
        assert not (
            await tool(service, stranger, "discover_workflows", {"query": live["id"]})
        )["workflows"]
        with pytest.raises(PlatformToolError):
            await tool(
                service, stranger, "start_background_workflow", order(live), "forged"
            )
        with pytest.raises(PlatformToolError):
            await tool(
                service,
                root,
                "start_background_workflow",
                {**order(live), "inputs": {"title": "合同", "version_id": "guessed"}},
                "extra",
            )


async def test_withdraw_agent_refuses_new_work_and_retains_admitted_work(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        agent = await new_specialist(client, service, root)
        draft = await post(client, DRAFTS, **flow(bound(agent)))
        path = f"{DRAFTS}/{draft['id']}"
        accepted = await proof(client, service, draft, agent)
        live = await post(client, path + "/publish", revision=1, proof_id=accepted)
        dispatch = "start_background_workflow"
        queued = await tool(service, root, dispatch, order(live), "before")
        await post(
            client,
            f"/api/agents/{agent['id']}/unpublish",
            expected_revision=agent["revision"],
        )
        assert not (
            await tool(service, root, "discover_workflows", {"query": live["id"]})
        )["workflows"]
        with pytest.raises(PlatformToolError):
            await tool(service, root, dispatch, order(live), "after")
        replay = await tool(service, root, dispatch, order(live), "before")
        assert replay["task_id"] == queued["task_id"]
        await complete(client, service, queued["task_id"], agent)


async def test_archive_and_restore_do_not_republish_or_revive_stale_proof(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        agent = await new_specialist(client, service, root)
        draft = await post(client, DRAFTS, **flow(bound(agent)))
        path = f"{DRAFTS}/{draft['id']}"
        accepted = await proof(client, service, draft, agent)
        live = await post(client, path + "/publish", revision=1, proof_id=accepted)
        archive = path + "/archive"
        assert (
            await client.post(archive, json={"revision": live["revision"]})
        ).status_code == 409
        offline = await post(client, path + "/unpublish", revision=live["revision"])
        archived = await post(client, archive, revision=offline["revision"])
        assert archived["archived"] and archived["current_version"] is None
        assert (
            await client.post(archive, json={"revision": offline["revision"]})
        ).status_code == 409
        revision = archived["revision"]
        request = {
            "revision": revision,
            "request_id": "archived",
            "inputs": {"title": "合同"},
        }
        assert (await client.post(path + "/trials", json=request)).status_code == 409
        assert (
            await client.put(path, json={"graph": draft["graph"], "revision": revision})
        ).status_code == 409
        reopened = await post(client, archive, revision=revision)
        assert not reopened["archived"] and reopened["current_version"] is None
        assert reopened["graph"] == draft["graph"]
        assert reopened["candidate_id"] != live["current_version"]
        stale = {"revision": reopened["revision"], "proof_id": accepted}
        assert (await client.post(path + "/publish", json=stale)).status_code == 409
        assert await proof(client, service, reopened, agent) != accepted
