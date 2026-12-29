"""The picker must never turn a private draft into an advertised capability."""

from contextlib import aclosing

from conftest import authenticated
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from test_agent_mcp import connection, probe, publish_trial
from test_task_coordination import series
from test_workflow_studio import DRAFTS
from test_workflow_versions import bound, flow, post

from orchmesh.platform import observation, transcript
from orchmesh.storage import Task, User


async def test_resources_reflect_published_and_pinned_versions_only(app):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as reader,
    ):
        service, root = await series(app, client, 0)
        async with service.db.sessions.begin() as session:
            (await session.get(User, root.owner)).is_superuser = True
        skills = []
        for name, flag in [
            ("packing-check", ""),
            ("manual-pack", "disable-model-invocation: true\n"),
        ]:
            data = f"---\nname: {name}\ndescription: 包装复核\n{flag}---\nPRIVATE_BODY"
            skill = (
                (
                    await client.post(
                        "/api/skills/upload",
                        files={"file": ("SKILL.md", data.encode())},
                    )
                )
                .raise_for_status()
                .json()
            )
            skills.append({key: skill[key] for key in ("id", "revision")})
        server = await connection(client, "warehouse")
        body = {
            "name": "复核",
            "instructions": "PRIVATE_PROMPT",
            "tools": [],
            "skills": skills,
            "mcps": [{"id": server["id"]}],
        }
        agent = await post(client, "/api/agents", **body)
        live = await publish_trial(client, service, root.owner, agent["id"])
        draft = await post(client, DRAFTS, **flow(bound(live)))
        path = DRAFTS + "/" + draft["id"] + "/resources"
        assert (await reader.get(path)).status_code == 404
        response = (await client.get(path)).raise_for_status()
        assert "PRIVATE_" not in response.text
        assert "private.example" not in response.text
        assert "author-secret" not in response.text
        (record,) = response.json()["agents"]
        assert record["version_id"] == live["published_version"]
        assert record["connections"] == {"warehouse": ["check"]}
        assert {s["name"]: s["mode"] for s in record["skills"]} == {
            "packing-check": "automatic",
            "manual-pack": "manual",
        }
        other = await post(reader, DRAFTS, **flow(bound(live)))
        assert (await reader.get(DRAFTS + "/" + other["id"] + "/resources")).json()[
            "agents"
        ] == []
        from test_workflows import run_step

        trial = await post(
            client,
            DRAFTS + "/" + draft["id"] + "/trials",
            revision=1,
            request_id="usage",
            inputs={"title": "试单"},
        )
        await run_step(service, trial["id"])
        detail = (await client.get("/api/tasks/" + trial["id"])).json()
        child = next(
            s["task_id"] for s in detail["workflow_steps"] if s["id"] == "translate"
        )
        usage = (await client.get("/api/tasks/" + child)).json()["workflow_skills"]
        assert usage == [
            {"name": "packing-check", "revision": skills[0]["revision"], "read": False}
        ]
        async with service.db.sessions() as session:
            task = await session.scalar(observation.TASKS.where(Task.id == child))
            read = ModelResponse(
                parts=[
                    ToolCallPart(
                        "read",
                        {"path": "/skills/packing-check/SKILL.md"},
                        tool_call_id="proof",
                    )
                ]
            )
            for receipt, expected in [({"error": "denied"}, False), ("guide", True)]:
                messages = transcript.project(
                    [
                        read,
                        ModelRequest(
                            parts=[
                                ToolReturnPart("read", receipt, tool_call_id="proof")
                            ]
                        ),
                    ]
                )
                used = await observation.workflow_skill_usage(session, task, messages)
                assert len(used) == 1 and used[0].read is expected
        changed = {**body, "skills": [], "expected_revision": live["revision"]}
        (
            await client.put("/api/agents/" + agent["id"], json=changed)
        ).raise_for_status()
        assert (await client.get(path)).json()["agents"] == [record]
        newer = await publish_trial(client, service, root.owner, agent["id"])
        versions = {
            a["version_id"]: a["skills"]
            for a in (await client.get(path)).json()["agents"]
        }
        assert versions == {
            live["published_version"]: record["skills"],
            newer["published_version"]: [],
        }
        await probe(client, server, param="integer")
        stale = (await client.get(path)).json()["agents"]
        assert all(a["connections"] == {"warehouse": None} for a in stale)
