import uuid
from contextlib import aclosing

from conftest import authenticated
from scenarios import task_row
from test_admin_task_deletion import promote

from orchmesh.storage import AgentDefinition, AgentVersion, Task

DEFINITION = {
    "name": "批量删除验收智能体",
    "description": "在独立测试数据库中创建",
    "instructions": "只用于确定性测试。",
    "tools": [],
}


async def create_agent(client):
    response = await client.post("/api/agents", json=DEFINITION)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_agent_batch_requires_admin_and_validates_entire_selection(app):
    admin, owner = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(admin), aclosing(owner):
        agent = await create_agent(owner)
        endpoint = "/api/admin/agents/delete"
        assert (
            await owner.post(endpoint, json={"agent_ids": [agent]})
        ).status_code == 403
        await promote(app, admin)
        for payload in (
            {"agent_ids": []},
            {"agent_ids": [agent] * 51},
            {"agent_ids": [""]},
            {"agent_ids": ["a" * 65]},
            {"agent_ids": [agent], "unexpected": True},
        ):
            assert (await admin.post(endpoint, json=payload)).status_code == 422
        response = await admin.post(endpoint, json={"agent_ids": [agent, "missing"]})
        assert response.status_code == 404
        async with app.state.db.sessions() as session:
            assert (await session.get(AgentDefinition, agent)).archived is False
        assert (await admin.get("/api/admin/agents")).json()["total"] == 1


async def test_agent_batch_keeps_versions_running_tasks_and_history(app):
    admin, owner = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(admin), aclosing(owner):
        await promote(app, admin)
        draft, published = await create_agent(owner), await create_agent(owner)
        unrelated = await create_agent(admin)
        owner_id = uuid.UUID((await owner.get("/api/me")).json()["id"])
        conversation = (await owner.post("/api/conversations")).json()["id"]
        version_id = str(uuid.uuid4())
        task_id = str(uuid.uuid4())
        async with app.state.db.sessions.begin() as session:
            session.add(
                AgentVersion(id=version_id, agent_id=published, definition=DEFINITION)
            )
            (
                await session.get(AgentDefinition, published)
            ).published_version = version_id
            row = task_row(
                owner_id,
                conversation,
                tid=task_id,
                agent=published,
                version=version_id,
                prompt="保留已接收的任务",
                outcome=None,
            )
            row.inputs.execution_spec["definition"] = {}
            session.add(row)
        response = await admin.post(
            "/api/admin/agents/delete", json={"agent_ids": [draft, published, draft]}
        )
        assert response.status_code == 200, response.text
        assert response.json() == {"deleted_agents": 2}
        listing = (await admin.get("/api/admin/agents")).json()
        assert listing["total"] == 1
        assert listing["items"][0]["id"] == unrelated
        assert listing["items"][0]["can_delete"] is True
        archived = (await admin.get("/api/admin/agents?status=archived")).json()
        assert archived["total"] == 2
        assert all(row["can_delete"] is False for row in archived["items"])
        assert (await admin.get("/api/admin/agents?status=published")).json()[
            "total"
        ] == 0
        assert (await owner.get("/api/agents?mine=true")).json() == []
        assert (await owner.get("/api/agents")).json() == []
        assert (await admin.get("/api/admin/overview")).json()["counts"]["agents"] == 1
        assert (await owner.get(f"/api/tasks/{task_id}")).status_code == 200
        async with app.state.db.sessions() as session:
            assert (
                await session.get(AgentVersion, version_id)
            ).definition == DEFINITION
            task = await session.get(Task, task_id)
            assert task.status == "running"
            assert task.definition == DEFINITION
            assert task.prompt == "保留已接收的任务"
            assert (await session.get(AgentDefinition, unrelated)).archived is False
        retry = await admin.post(
            "/api/admin/agents/delete", json={"agent_ids": [draft, published]}
        )
        assert retry.status_code == 200
        assert retry.json() == {"deleted_agents": 0}
