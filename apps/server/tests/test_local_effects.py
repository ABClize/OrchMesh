"""A local receipt commits with its business change. Until then no grant exists."""

from contextlib import aclosing

import pytest
from conftest import authenticated
from scenarios import admit, configure, provide_export, start
from sqlalchemy import event, select
from test_skill_authoring import content
from test_task_coordination import published, series
from toolkit import invoke

from orchmesh.platform import skill_authoring
from orchmesh.platform.coordination import task_result, task_statuses
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.operations import begin_effect, record_evidence
from orchmesh.storage import (
    AgentDefinition,
    Delegation,
    Memory,
    Operation,
    SkillDraft,
    Task,
)


def skill_files(monkeypatch, manager, tid):
    directory = provide_export(monkeypatch, manager, tid) / "proof"
    directory.mkdir(parents=True)
    (directory / "SKILL.md").write_text(content())
    return {"path": "/workspace/proof"}


@pytest.mark.parametrize(
    "name,table",
    [
        ("remember_preference", Memory),
        ("save_agent_draft", AgentDefinition),
        ("save_skill_draft", SkillDraft),
        ("start_agent_task", Delegation),
    ],
)
async def test_receipt_failure_rolls_back_change_then_original_call_replays(
    app, monkeypatch, name, table
):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        if name == "start_agent_task":
            agent = await published(manager, owner)
            args = {"agent_id": agent, "task": "quote", "delivery": "report"}
        elif name == "save_skill_draft":
            args = skill_files(monkeypatch, manager, tid)
        elif name == "save_agent_draft":
            args = {"name": "Helper", "instructions": "Help"}
        else:
            args = {"content": "请用中文"}

        def interrupt(mapper, connection, operation):
            assert operation.tool == name and operation.receipt
            raise RuntimeError("receipt unavailable")

        event.listen(Operation, "before_insert", interrupt)
        try:
            with pytest.raises(RuntimeError, match="receipt unavailable"):
                await invoke(manager, token, name, args)
        finally:
            event.remove(Operation, "before_insert", interrupt)
        async with manager.db.sessions() as session:
            assert not await session.scalar(select(table))
            assert not await session.scalar(select(Operation))
            assert not await session.scalar(select(Task).where(Task.parent_id == tid))
        saved = await invoke(manager, token, name, args)
        assert await invoke(manager, token, name, args) == saved
        if name == "save_agent_draft":
            saved = saved.metadata["agent_card"]
        async with manager.db.sessions() as session:
            assert (await session.scalars(select(table))).one()
            assert (await session.scalars(select(Operation))).one().receipt[
                "result"
            ] == saved


async def test_skill_rechecks_unconfirmed_effect_after_preparing_files(
    app, monkeypatch
):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        token = await start(manager, tid)
        args = skill_files(monkeypatch, manager, tid)
        prepare = skill_authoring.prepare_bundle

        async def race(root):
            bundle = await prepare(root)
            async with manager.db.sessions.begin() as session:
                task = await session.get(Task, tid)
                await begin_effect(session, task, "op", "mcp__journal__post", {})
            return bundle

        monkeypatch.setattr(skill_authoring, "prepare_bundle", race)
        result = await invoke(manager, token, "save_skill_draft", args)
        assert result["error"] == "PENDING_OPERATION"
        async with manager.db.sessions() as session:
            assert not await session.scalar(select(SkillDraft))


async def test_pending_effect_blocks_first_collection_not_reads_or_observation(app):
    async with aclosing(await authenticated(app)) as client:
        manager, parent, seen, fresh, running = await series(app, client, count=3)
        async with manager.db.sessions.begin() as session:
            for token in (seen, fresh):
                await finish(
                    session, manager, token, "succeeded", {"summary": "private"}
                )
        collected = await task_result(manager, parent, seen.task_id)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, parent.task_id)
            await begin_effect(session, task, "op", "mcp__journal__post", {})
        assert await task_result(manager, parent, seen.task_id) == collected
        assert (await task_result(manager, parent, running.task_id))[
            "status"
        ] == "running"
        blocked = await invoke(
            manager, parent, "get_task_result", {"task_id": fresh.task_id}
        )
        assert blocked["error"] == "PENDING_OPERATION" and "private" not in str(blocked)
        rows = await task_statuses(manager, parent)
        assert {r["task_id"] for r in rows if r["collected"]} == {seen.task_id}
        await record_evidence(
            manager, parent, "op", "mcp__journal__post", {}, {"ok": True}
        )
        assert (await task_result(manager, parent, fresh.task_id))[
            "result"
        ] == "private"
