"""Private preferences are limited to a user's direct, non-trial conversations."""

import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from pydantic import ValidationError
from scenarios import admit, configure, start
from test_task_coordination import published, series
from toolkit import invoke

from orchmesh.platform import preferences
from orchmesh.platform.operations import begin_effect, record_evidence
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Conversation, Memory, Task

MEMORY = "/api/context/memory"
SETTINGS = "/api/memory-settings"


async def selected(manager, tid: str) -> list[str]:
    async with manager.db.sessions() as session:
        task = await session.get(Task, tid)
        assert task is not None
        return await preferences.selected(session, task)


async def test_preferences_prioritize_the_addressed_agent_and_keep_whole_entries(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, root = await admit(manager, client)
        agent = await published(manager, owner)
        cid = (
            await client.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        tid = await manager.admit(owner, cid, "Work", "direct")
        first = "🧾" * 1024
        second = "元" * 1022
        async with manager.db.sessions.begin() as session:
            session.add_all(
                [
                    Memory(
                        owner_id=owner, agent_id=agent, content=second, created_at="01"
                    ),
                    Memory(
                        owner_id=owner, agent_id=agent, content=first, created_at="02"
                    ),
                    Memory(owner_id=owner, content="中文", created_at="03"),
                    Memory(owner_id=owner, content="不截断", created_at="04"),
                    Memory(owner_id=owner, content=first, created_at="05"),
                    Memory(owner_id=owner, content="长" * 1025),
                    Memory(owner_id=owner, content="停用", enabled=False),
                    Memory(owner_id=owner, agent_id="other", content="other agent"),
                    Memory(owner_id=uuid.uuid4(), content="other account"),
                ]
            )
        assert await selected(manager, tid) == [first, second, "中文"]
        assert await selected(manager, root) == [first, "不截断", "中文"]
        await client.put(SETTINGS, json={"enabled": False})
        assert await selected(manager, tid) == []
        assert await selected(manager, root) == []


async def test_selection_counts_unique_entries_after_filtering(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            for index in [*range(24), 23, 23]:
                session.add(
                    Memory(owner_id=owner, content=str(index), created_at=f"{index:02}")
                )
        assert await selected(manager, tid) == [str(i) for i in range(23, 3, -1)]


async def test_delegated_task_cannot_save_even_with_a_stale_tool_definition(app):
    async with aclosing(await authenticated(app)) as client:
        service, _, child = await series(app, client, 1)
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(service, child, "remember_preference", {"content": "Private"})
        assert (await client.get(MEMORY)).json() == []
        await client.post(MEMORY, json={"content": "Owner only"})
        assert await selected(service, child.task_id) == []


async def test_draft_trial_cannot_save_personal_preferences(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        response = await client.post(
            "/api/agents", json={"name": "Draft", "instructions": "Try"}
        )
        agent = response.raise_for_status().json()
        conversation = await client.post(
            "/api/conversations",
            json={"agent_id": agent["id"], "trial_revision": agent["revision"]},
        )
        cid = conversation.raise_for_status().json()["id"]
        tid = await manager.admit(owner, cid, "Try", "trial")
        token = await start(manager, tid)
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(manager, token, "remember_preference", {"content": "Private"})
        assert (await client.get(MEMORY)).json() == []
        await client.post(MEMORY, json={"content": "Owner only"})
        assert await selected(manager, tid) == []


async def test_private_skill_trial_cannot_read_or_write_preferences(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(manager, client)
        token = await start(manager, tid)
        async with manager.db.sessions.begin() as session:
            conversation = await session.get(Conversation, cid)
            assert conversation is not None
            conversation.skill_trial = {"draft_id": "private"}
            session.add(Memory(owner_id=owner, content="Private"))
        assert await selected(manager, tid) == []
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(manager, token, "remember_preference", {"content": "Private"})


async def test_unresolved_write_blocks_new_preference_but_not_prior_result(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        old = {"content": "既有偏好"}
        new = {"content": "后续偏好"}
        saved = await invoke(manager, token, "remember_preference", old, "old")
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            assert (
                await begin_effect(session, task, "op", "mcp__test__write", {}) is None
            )
        assert await invoke(manager, token, "remember_preference", old, "old") == saved
        blocked = await invoke(manager, token, "remember_preference", new, "new")
        assert blocked["error"] == "PENDING_OPERATION"
        assert await selected(manager, tid) == [old["content"]]
        await record_evidence(
            manager, token, "op", "mcp__test__write", {}, {"done": True}
        )
        await invoke(manager, token, "remember_preference", new, "next")
        assert set(await selected(manager, tid)) == {old["content"], new["content"]}


async def test_duplicate_tool_calls_reuse_only_an_enabled_preference_in_scope(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        agent = await published(manager, owner)
        cid = (
            await client.post("/api/conversations", json={"agent_id": agent})
        ).json()["id"]
        direct = await manager.admit(owner, cid, "Work", "agent")
        other = await start(manager, direct)
        args = {"content": "  请用中文。  "}
        first = await invoke(manager, token, "remember_preference", args, "save")
        trimmed = {"content": "请用中文。"}
        second = await invoke(manager, token, "remember_preference", trimmed, "again")
        assert first == second and first["scope"] == "personal"
        scoped = await invoke(manager, other, "remember_preference", trimmed)
        assert scoped["scope"] == "agent" and scoped["memory_id"] != first["memory_id"]
        assert len((await client.get(MEMORY)).json()) == 2
        path = f"{MEMORY}/{first['memory_id']}"
        await client.put(path, json={**trimmed, "enabled": False})
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(manager, token, "remember_preference", trimmed, "disabled")
        assert await selected(manager, tid) == []
        assert await selected(manager, direct) == ["请用中文。"]
        await client.put(path, json={**trimmed, "enabled": True})
        assert await selected(manager, tid) == ["请用中文。"]


async def test_tool_rejects_oversize_entries_without_truncation(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        with pytest.raises(ValidationError):
            await invoke(
                manager, token, "remember_preference", {"content": "字" * 1025}
            )
        assert (await client.get(MEMORY)).json() == []


async def test_legacy_disabled_preference_cannot_be_recreated_by_trimming(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        async with manager.db.sessions.begin() as session:
            session.add(Memory(owner_id=owner, content="\n中文\t", enabled=False))
        with pytest.raises(PlatformToolError, match="MEMORY_DISABLED"):
            await invoke(manager, token, "remember_preference", {"content": "中文"})
        assert await selected(manager, tid) == []


async def test_memory_management_remains_available_while_injection_is_off(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        await client.put(SETTINGS, json={"enabled": False})
        saved = await client.post(MEMORY, json={"content": " 中文 "})
        identifier = saved.raise_for_status().json()["id"]
        again = await client.post(MEMORY, json={"content": "中文"})
        assert again.raise_for_status().json()["id"] == identifier
        assert await selected(manager, tid) == []
        path = f"{MEMORY}/{identifier}"
        await client.put(path, json={"content": "中文", "enabled": False})
        conflict = await client.post(MEMORY, json={"content": "中文"})
        assert conflict.status_code == 409
        await client.put(path, json={"content": "中文优先"})
        await client.put(SETTINGS, json={"enabled": True})
        assert await selected(manager, tid) == []
        await client.put(path, json={"content": "中文优先", "enabled": True})
        assert await selected(manager, tid) == ["中文优先"]
        second = (await client.post(MEMORY, json={"content": "另一条"})).json()["id"]
        conflict = await client.put(f"{MEMORY}/{second}", json={"content": "中文优先"})
        assert conflict.status_code == 409


async def test_legacy_long_preferences_can_be_managed_but_never_injected(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        old = "旧" * 1025
        async with manager.db.sessions.begin() as session:
            session.add(Memory(id="legacy", owner_id=owner, content=old))
        assert await selected(manager, tid) == []
        path = f"{MEMORY}/legacy"
        toggle = await client.put(path, json={"content": old, "enabled": False})
        assert toggle.status_code == 200
        assert (await client.get(MEMORY)).json()[0]["content"] == old
        for invalid in ("新" * 1025, "   "):
            body = {"content": invalid}
            assert (await client.post(MEMORY, json=body)).status_code == 422
            assert (await client.put(path, json=body)).status_code == 422
        shortened = {"content": "新" * 1024, "enabled": True}
        assert (await client.put(path, json=shortened)).status_code == 200
        assert await selected(manager, tid) == [shortened["content"]]
        assert (await client.delete(path)).status_code == 200
        assert await selected(manager, tid) == []
        doc = await client.post("/api/context/knowledge", json={"content": old})
        assert doc.status_code == 201
