"""Execution activation follows a main Session without crossing task permissions."""

import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from test_session_lifecycle import admit, configure

from orchmesh.platform.tools import invoke
from orchmesh.storage import AgentDefinition, AgentVersion, Conversation, Task


async def task_record(manager, task_id):
    async with manager.db.sessions() as session:
        return await session.get(Task, task_id)


async def activate(manager, task_id):
    task = await task_record(manager, task_id)
    await invoke(manager, task, "request_execution", {}, "enable-execution")


async def finish(manager, task_id):
    async with manager.db.sessions.begin() as session:
        task = await session.get(Task, task_id)
        task.status = "completed"
        task.session_start_seq = 0
        task.session_end_seq = 0


@pytest.mark.parametrize("enabled", [False, True])
async def test_main_followup_retains_only_previously_enabled_execution(
    app, monkeypatch, enabled
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, first_id = await admit(manager, client)
        first = await task_record(manager, first_id)
        assert first.sandbox is False
        if enabled:
            await activate(manager, first_id)
        await finish(manager, first_id)
        second_id = await manager.admit(owner, cid, "Continue the script", "followup")
        second = await task_record(manager, second_id)
        assert second.sandbox is enabled
        assert second.session_id == first.session_id
        assert second.root_id == second.id != first.root_id
        assert manager.sandboxes.root(second.id) != manager.sandboxes.root(first.id)
        assert manager.sandboxes.workspace(second) == manager.sandboxes.workspace(first)
        repeated = await manager.admit(owner, cid, "Continue the script", "followup")
        assert repeated == second_id
        assert manager.client.enqueue_in_transaction.call_count == 2


async def test_each_delegation_starts_without_inheriting_parent_or_sibling_execution(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, parent_id = await admit(manager, client)
        await activate(manager, parent_id)
        parent = await task_record(manager, parent_id)
        first_id = await manager.admit(
            owner, cid, "Child work", "child-one", parent=parent
        )
        first = await task_record(manager, first_id)
        assert first.sandbox is False
        await activate(manager, first_id)
        await finish(manager, first_id)
        second_id = await manager.admit(
            owner, cid, "Another child work", "child-two", parent=parent
        )
        second = await task_record(manager, second_id)
        assert second.sandbox is False
        assert second.session_id not in (parent.session_id, first.session_id)
        assert manager.sandboxes.workspace(second) != manager.sandboxes.workspace(first)
        assert manager.sandboxes.workspace(second) != manager.sandboxes.workspace(
            parent
        )


@pytest.mark.parametrize("main_enabled", [False, True])
async def test_latest_delegation_does_not_change_main_execution_state(
    app, monkeypatch, main_enabled
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, parent_id = await admit(manager, client)
        if main_enabled:
            await activate(manager, parent_id)
        parent = await task_record(manager, parent_id)
        child_id = await manager.admit(owner, cid, "Child work", "child", parent=parent)
        if not main_enabled:
            await activate(manager, child_id)
        await finish(manager, child_id)
        await finish(manager, parent_id)
        next_id = await manager.admit(owner, cid, "Next main request", "next-main")
        assert (await task_record(manager, next_id)).sandbox is main_enabled


async def test_current_published_permissions_override_previous_execution(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        async with manager.db.sessions.begin() as session:
            session.add(
                AgentDefinition(
                    id="executor",
                    owner_id=owner,
                    name="Executor",
                    published_version="v1",
                )
            )
            for version, tools in (("v1", ["execution"]), ("v2", [])):
                session.add(
                    AgentVersion(
                        id=version,
                        agent_id="executor",
                        definition={"name": "Executor", "tools": tools},
                    )
                )
            conversation = await session.get(Conversation, cid)
            conversation.agent_id = "executor"
        first_id = await manager.admit(owner, cid, "Run a script", "before-revocation")
        await activate(manager, first_id)
        await finish(manager, first_id)
        async with manager.db.sessions.begin() as session:
            agent = await session.get(AgentDefinition, "executor")
            agent.published_version = "v2"
        second_id = await manager.admit(owner, cid, "Continue", "after-revocation")
        second = await task_record(manager, second_id)
        assert second.definition["tools"] == []
        assert second.sandbox is False
        await finish(manager, second_id)
        # Re-enabling a capability does not revive activation from an older Task.
        async with manager.db.sessions.begin() as session:
            agent = await session.get(AgentDefinition, "executor")
            agent.published_version = "v1"
        third_id = await manager.admit(owner, cid, "New work", "after-reenable")
        assert (await task_record(manager, third_id)).sandbox is False


async def test_execution_activation_does_not_cross_conversations(app, monkeypatch):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, _, first_id = await admit(manager, client)
        await activate(manager, first_id)
        await finish(manager, first_id)
        cid = (await client.post("/api/conversations")).json()["id"]
        next_id = await manager.admit(
            owner, cid, "Independent work", "new-conversation"
        )
        assert (await task_record(manager, next_id)).sandbox is False


async def test_repeated_execution_request_is_ready_without_another_activation(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, task_id = await admit(manager, client)
        task = await task_record(manager, task_id)
        first = await invoke(manager, task, "request_execution", {}, "first-request")
        repeat = await invoke(manager, task, "request_execution", {}, "second-request")
        replay = await invoke(manager, task, "request_execution", {}, "first-request")
        assert first["status"] == "execution_requested"
        assert repeat == {"status": "execution_ready", "workspace": "/workspace"}
        assert replay == first
