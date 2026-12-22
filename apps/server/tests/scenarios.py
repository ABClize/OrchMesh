"""Business fixtures. Only scheduling is mocked. Claims and SQL stay real."""

import uuid
from unittest.mock import Mock

from pydantic import SecretStr
from toolkit import invoke

from orchmesh.config import ModelProfile
from orchmesh.platform.coordination import Claim, claim
from orchmesh.platform.lifecycle import finish
from orchmesh.storage import Task, TaskInput, now_utc


def configure(app):
    manager = app.state.manager
    manager.settings.models = [
        ModelProfile(
            key="unit",
            name="Unit",
            id="test-model",
            base_url="https://example.invalid/v1",
            api_key=SecretStr("fixture"),
            reasoning_efforts={},
        )
    ]
    manager.client = Mock()
    return manager


async def admit(manager, client, text="Work", request_id="lifecycle-first"):
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    return owner, cid, await manager.admit(owner, cid, text, request_id)


async def start(manager, tid) -> Claim:
    async with manager.db.sessions.begin() as session:
        return await claim(session, tid)


async def complete(manager, tid, *, summary="done"):
    token = await start(manager, tid)
    async with manager.db.sessions.begin() as session:
        await finish(session, manager, token, "succeeded", {"summary": summary})


async def execute_tool(manager, task, name, arguments, key):
    async with manager.db.sessions.begin() as session:
        row = await session.get(Task, task.id)
        token = (
            await claim(session, row.id)
            if row.status == "accepted"
            else Claim.current(row)
        )
    return await invoke(manager, token, name, arguments, key)


def task_row(
    owner,
    cid,
    *,
    tid=None,
    root=None,
    parent=None,
    agent=None,
    name="Agent",
    version="assistant-v1",
    prompt="test",
    outcome: str | None = "succeeded",
    summary="done",
    error=None,
    created=None,
    grants=None,
    mcps=None,
    tools=None,
    legacy=False,
):
    """Seed a projection-only task without a fake Harness log or VM."""
    tid = tid or str(uuid.uuid4())
    stamp = created or now_utc()
    return Task(
        id=tid,
        root_id=root or tid,
        parent_id=parent,
        owner_id=owner,
        conversation_id=cid,
        version_id=version,
        request_key=tid,
        created_at=stamp,
        started_at=stamp,
        writer_epoch=1,
        outcome=outcome,
        finished_at=stamp if outcome else None,
        stop_requested_at=stamp if outcome == "cancelled" else None,
        resolution={"summary": summary, "error": error} if outcome else None,
        inputs=TaskInput(
            session_key=str(uuid.uuid4()),
            request_body={"prompt": prompt, "delivery": "report"}
            if parent
            else {"prompt": prompt},
            execution_spec={
                "agent_id": agent,
                "agent_name": name,
                "model": {"key": "unit", "id": "test-model", "reasoning": "default"},
                "definition": {
                    "name": name,
                    "instructions": "Assist.",
                    "tools": tools or [],
                },
                "legacy": legacy,
                "grants": grants or [],
                "mcps": mcps or [],
                "platform_prompt": "Use tools safely.",
                "run_timeout": 60,
                "task_request_limit": 50,
                "max_tasks_per_root": 32,
            },
        ),
    )


async def seed(app, client):
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    root = task_row(owner, cid, name="Same agent", agent="shared-agent")
    child = task_row(
        owner,
        cid,
        root=root.id,
        parent=root.id,
        name="Same agent",
        agent="shared-agent",
    )
    async with app.state.db.sessions.begin() as session:
        session.add_all([root, child])
    return cid, root.id, child.id


def provide_export(monkeypatch, manager, tid):
    """Supply a real ZIP as the guest transfer, without KVM or any host commands."""
    import io
    import zipfile
    from contextlib import asynccontextmanager

    from orchmesh.platform import workfiles

    root = manager.settings.data_dir / "guest-fixture" / tid

    @asynccontextmanager
    async def guest(token):
        assert token.task_id == tid
        yield root

    async def export(ws, relative, limit):
        folder = ws / relative
        if not folder.is_dir():
            raise FileNotFoundError
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for file in folder.rglob("*"):
                if file.is_file():
                    archive.write(file, file.relative_to(folder))
        return data.getvalue(), 0

    monkeypatch.setattr(manager.sandboxes, "workspace", guest)
    monkeypatch.setattr(workfiles, "pack", export)
    return root


async def staged_packages(session, bindings, root):
    from orchmesh.platform.sandboxes import stage
    from orchmesh.platform.skills import bound_packages
    from orchmesh.storage import SkillRevision

    # Some catalog tests supply an unexpanded ID and revision.
    frozen = []
    for item in bindings:
        rev = await session.get(SkillRevision, item["revision"])
        frozen.append({"name": rev.definition["name"], **item})
    packages = await bound_packages(session, frozen)
    stage(root, [(r.definition["name"], r.files) for r in packages], [], None, 1)
    return [r.definition for r in packages]
