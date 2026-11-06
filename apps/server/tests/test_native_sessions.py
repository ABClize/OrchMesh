"""Native conversation persistence, without a network model or production data."""

import asyncio
import json
import uuid
from contextlib import aclosing
from pathlib import Path
from unittest.mock import Mock

import pytest
from conftest import authenticated
from sqlalchemy import select

from orchmesh.config import ModelProfile
from orchmesh.dsh.messages import Messages
from orchmesh.storage import Artifact, Conversation, Task


def admission(app):
    manager = app.state.manager
    manager.settings.models = [
        ModelProfile(
            key="native-test",
            name="Native session test",
            id="test-model",
            base_url="https://example.invalid/v1",
            api_key="unused-test-key",
            reasoning_efforts={},
        )
    ]
    manager.client = Mock()
    return manager


async def test_followup_tasks_share_session_without_reinjecting_ui_history(app):
    manager = admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        first = await client.post(
            url, json={"text": "First instruction", "request_id": "native-first"}
        )
        assert first.status_code == 202, first.text
        async with app.state.db.sessions.begin() as session:
            old = await session.get(Task, first.json()["id"])
            session_id = old.session_id
            assert session_id and session_id != old.id
            old.status = "completed"
            old.session_start_seq, old.session_end_seq = 0, 20
            old.messages = [
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "UI projection only"}],
                }
            ]
        second = await client.post(
            url, json={"text": "Second instruction", "request_id": "native-second"}
        )
        assert second.status_code == 202, second.text
        assert second.json()["id"] != first.json()["id"]
        async with app.state.db.sessions() as session:
            conversation = await session.get(Conversation, cid)
            current = await session.get(Task, second.json()["id"])
            assert current.session_id == conversation.session_id == session_id
            assert current.root_id == current.id and current.parent_id is None
            assert current.context == []
            assert current.session_start_seq is None
            assert current.session_end_seq is None
        assert manager.client.enqueue_in_transaction.call_count == 2


@pytest.mark.parametrize("status", ["stopped", "failed"])
async def test_terminal_previous_task_does_not_drop_native_session(app, status):
    admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        first = await client.post(
            url, json={"text": "Previous work", "request_id": "terminal-first"}
        )
        assert first.status_code == 202, first.text
        async with app.state.db.sessions.begin() as session:
            previous = await session.get(Task, first.json()["id"])
            session_id = previous.session_id
            previous.status = status
            previous.session_start_seq, previous.session_end_seq = 0, 13
        second = await client.post(
            url, json={"text": "New work", "request_id": "terminal-second"}
        )
        assert second.status_code == 202, second.text
        async with app.state.db.sessions() as session:
            current = await session.get(Task, second.json()["id"])
            assert current.session_id == session_id
            assert current.error is None and current.status == "queued"


async def test_children_and_other_conversations_have_separate_sessions(app):
    manager = admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        other = (await client.post("/api/conversations")).json()["id"]
        root_id = await manager.admit(owner, cid, "Root", "isolation-root")
        async with app.state.db.sessions() as session:
            parent = await session.get(Task, root_id)
        child_ids = [
            await manager.admit(
                owner, cid, f"Child {index}", f"isolation-child-{index}", parent=parent
            )
            for index in range(2)
        ]
        other_id = await manager.admit(owner, other, "Other", "isolation-other")
        async with app.state.db.sessions() as session:
            rows = [
                await session.get(Task, identifier)
                for identifier in [root_id, *child_ids, other_id]
            ]
            assert len({row.session_id for row in rows}) == 4
            assert all(row.session_id for row in rows)
            assert all(row.session_id != row.id for row in rows)
            for child in rows[1:3]:
                assert child.parent_id == child.root_id == root_id
                assert child.context == []
            conversation = await session.get(Conversation, cid)
            assert conversation.session_id == rows[0].session_id


async def test_request_dedup_preserves_session_and_owner_boundary(app):
    manager = admission(app)
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        cid = (await one.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        payload = {"text": "Exact work", "request_id": "same-request"}
        first = await one.post(url, json=payload)
        retry = await one.post(url, json=payload)
        assert first.status_code == retry.status_code == 202
        assert retry.json() == first.json()
        assert manager.client.enqueue_in_transaction.call_count == 1
        assert (await two.post(url, json=payload)).status_code == 404
        assert (
            await one.post(url, json={**payload, "text": "Changed work"})
        ).status_code == 409
        other = (await two.post("/api/conversations")).json()["id"]
        accepted = await two.post(f"/api/conversations/{other}/runs", json=payload)
        assert accepted.status_code == 202
        async with app.state.db.sessions() as session:
            first_task = await session.get(Task, first.json()["id"])
            other_task = await session.get(Task, accepted.json()["id"])
            assert first_task.session_id != other_task.session_id
            assert first_task.owner_id != other_task.owner_id


async def test_failed_admission_rolls_back_session_binding(app):
    manager = admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions() as session:
            before = (await session.get(Conversation, cid)).session_id
        manager.client.enqueue_in_transaction.side_effect = RuntimeError(
            "enqueue failed"
        )
        with pytest.raises(RuntimeError, match="enqueue failed"):
            await manager.admit(owner, cid, "Rollback", "rollback-session")
        async with app.state.db.sessions() as session:
            assert (await session.get(Conversation, cid)).session_id == before
            assert await session.scalar(select(Task.id)) is None


async def test_input_manifest_freezes_current_and_inherited_authorized_artifacts(app):
    manager = admission(app)
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        stranger = uuid.UUID((await two.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        other = (await one.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            conversation = await session.get(Conversation, cid)
            conversation.session_fork = {
                "input_ids": [
                    "inherited-input",
                    "inherited-output",
                    "foreign-inherited",
                ]
            }
            for identifier, artifact_owner, conversation_id, task_id in (
                ("current-input", owner, cid, "input"),
                ("current-output", owner, cid, "completed-task"),
                ("inherited-input", owner, other, "input"),
                ("inherited-output", owner, other, "completed-source-task"),
                ("unrelated-own", owner, other, "input"),
                ("foreign-current", stranger, cid, "input"),
                ("foreign-inherited", stranger, other, "completed-foreign-task"),
            ):
                session.add(
                    Artifact(
                        id=identifier,
                        owner_id=artifact_owner,
                        conversation_id=conversation_id,
                        task_id=task_id,
                        name=identifier + ".txt",
                        path=str(manager.settings.data_dir / (identifier + ".txt")),
                        digest="0" * 64,
                        size=0,
                    )
                )
        task_id = await manager.admit(owner, cid, "Use authorized files", "manifest")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, task_id)
            expected = {
                "current-input",
                "current-output",
                "inherited-input",
                "inherited-output",
            }
            assert {item["id"] for item in task.context} == expected
            for item in task.context:
                assert item == {
                    "id": item["id"],
                    "name": item["id"] + ".txt",
                    "path": f"/workspace/inputs/{item['id']}/{item['id']}.txt",
                }


async def test_stopped_task_cannot_admit_followup_while_writer_remains_attached(app):
    manager = admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}/runs"
        first = await client.post(
            url, json={"text": "Stop me", "request_id": "stop-first"}
        )
        assert first.status_code == 202, first.text
        task_id = first.json()["id"]
        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.status = "stopped"
            task.session_start_seq, task.session_end_seq = 0, 9
        manager.live[task_id] = Messages()
        try:
            blocked = await client.post(
                url, json={"text": "Too early", "request_id": "stop-next"}
            )
            assert blocked.status_code == 409, blocked.text
            assert manager.client.enqueue_in_transaction.call_count == 1
        finally:
            manager.live.pop(task_id)
        accepted = await client.post(
            url, json={"text": "Now idle", "request_id": "stop-next"}
        )
        assert accepted.status_code == 202, accepted.text


async def test_native_fork_freezes_selected_prefix_and_preserves_source(app):
    admission(app)
    store = app.state.manager.settings.data_dir / "dsh" / "sessions"
    metadata = await run_probe(app, store, "seed-api")
    one, two = await authenticated(app), await authenticated(app, "two@example.com")
    async with aclosing(one), aclosing(two):
        owner = uuid.UUID((await one.get("/api/me")).json()["id"])
        cid = (await one.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}"
        async with app.state.db.sessions.begin() as session:
            source = await session.get(Conversation, cid)
            source.session_id = metadata["sessionId"]
            for index, identifier in enumerate(("first", "second")):
                session.add(
                    Task(
                        id=identifier,
                        root_id=identifier,
                        owner_id=owner,
                        request_id=identifier,
                        conversation_id=cid,
                        prompt=identifier,
                        definition={},
                        session_id=metadata["sessionId"],
                        session_start_seq=metadata[identifier]["start"],
                        session_end_seq=metadata[identifier]["end"],
                        status="completed",
                        created_at=f"2026-01-01T00:00:0{index}+00:00",
                    )
                )
        before = {path: path.read_bytes() for path in store.rglob("*.jsonl")}
        assert before
        assert (await two.post(url + "/fork")).status_code == 404
        assert (
            await one.post(url + "/fork", json={"source_task_id": "unrelated"})
        ).status_code == 404
        response = await one.post(url + "/fork", json={"source_task_id": "first"})
        assert response.status_code == 201, response.text
        child_id = response.json()["id"]
        child = (await one.get(f"/api/conversations/{child_id}")).json()
        displayed = json.dumps(child["messages"])
        assert "USER_INPUT:first" in displayed
        assert "PERSISTED_NATIVE_TOOL_RESULT" in displayed
        assert "USER_INPUT:second" not in displayed
        async with app.state.db.sessions() as session:
            fork = await session.get(Conversation, child_id)
            assert fork.session_id != metadata["sessionId"]
            assert fork.session_fork["boundary"] == metadata["first"]["end"] - 1
            assert fork.session_fork["source_task"] == "first"
        assert {path: path.read_bytes() for path in store.rglob("*.jsonl")} == before

        async with app.state.db.sessions.begin() as session:
            task = await session.get(Task, "second")
            task.status = "stopped"
        app.state.manager.live["second"] = Messages()
        try:
            assert (await one.post(url + "/fork")).status_code == 409
        finally:
            app.state.manager.live.pop("second")


async def test_sql_only_history_fork_is_display_only_with_explicit_notice(app):
    admission(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            # The migration freezes existing split-session conversations.
            (await session.get(Conversation, cid)).legacy = True
            session.add(
                Task(
                    id="old-sql-only",
                    root_id="old-sql-only",
                    owner_id=owner,
                    request_id="old-sql-only",
                    conversation_id=cid,
                    definition={},
                    prompt="Old request",
                    status="completed",
                    messages=[
                        {
                            "role": "user",
                            "content": [{"type": "text", "text": "DISPLAY_ONLY"}],
                        }
                    ],
                )
            )
        url = f"/api/conversations/{cid}"
        source = (await client.get(url)).json()
        assert source["read_only"]
        assert (
            await client.post(url + "/runs", json={"text": "No replay"})
        ).status_code == 409
        response = await client.post(url + "/fork")
        assert response.status_code == 201, response.text
        child_id = response.json()["id"]
        child = (await client.get(f"/api/conversations/{child_id}")).json()
        assert "DISPLAY_ONLY" in json.dumps(child["messages"])
        async with app.state.db.sessions() as session:
            fork = await session.get(Conversation, child_id)
            assert "仅供查看" in fork.history_notice
            assert "空白上下文" in fork.history_notice
            assert not fork.session_fork.get("root")
        admitted = await client.post(
            f"/api/conversations/{child_id}/runs",
            json={"text": "New native request", "request_id": "display-fork-first"},
        )
        assert admitted.status_code == 202, admitted.text
        async with app.state.db.sessions() as session:
            task = await session.get(Task, admitted.json()["id"])
            assert task.context == []


async def test_second_native_fork_keeps_inherited_display_only_warning(app):
    manager = admission(app)
    store = manager.settings.data_dir / "dsh" / "sessions"
    metadata = await run_probe(app, store, "seed-api")
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        notice = (
            "原对话没有可继承的原生日志。以下历史仅供查看，新消息从空白上下文开始。"
        )
        display_reference = "DISPLAY_ONLY_REF @artifacts/old/report.md"
        async with app.state.db.sessions.begin() as session:
            source = await session.get(Conversation, cid)
            source.session_id = metadata["sessionId"]
            source.history_notice = notice
            source.legacy_messages = [
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": display_reference}],
                }
            ]
            session.add(
                Task(
                    id="native-after-display-fork",
                    root_id="native-after-display-fork",
                    owner_id=owner,
                    request_id="native-after-display-fork",
                    conversation_id=cid,
                    definition={},
                    prompt="USER_INPUT:first",
                    status="completed",
                    session_id=metadata["sessionId"],
                    session_start_seq=metadata["first"]["start"],
                    session_end_seq=metadata["first"]["end"],
                    messages=[
                        {
                            "role": "user",
                            "content": [{"type": "text", "text": "USER_INPUT:first"}],
                        }
                    ],
                )
            )
        before = {path: path.read_bytes() for path in store.rglob("*.jsonl")}
        assert before and all(b"DISPLAY_ONLY_REF" not in raw for raw in before.values())
        response = await client.post(f"/api/conversations/{cid}/fork")
        assert response.status_code == 201, response.text
        assert "仅供查看" in response.json()["history_notice"]
        assert "空白上下文" in response.json()["history_notice"]
        child_id = response.json()["id"]
        child = (await client.get(f"/api/conversations/{child_id}")).json()
        assert display_reference in json.dumps(child["messages"])
        assert "USER_INPUT:first" in json.dumps(child["messages"])
        assert child["history_notice"] == notice
        async with app.state.db.sessions() as session:
            fork = await session.get(Conversation, child_id)
            assert fork.session_fork["sessionId"] == metadata["sessionId"]
            assert fork.session_fork["boundary"] == metadata["first"]["end"] - 1
            assert fork.session_id != metadata["sessionId"]
        assert {path: path.read_bytes() for path in store.rglob("*.jsonl")} == before


async def test_old_split_session_fork_uses_one_native_log_without_merging(app):
    manager = admission(app)
    task_id = "old-native-last"
    store = manager.settings.data_dir / "tasks" / task_id / "sessions"
    await run_probe(app, store, "seed-legacy")
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        async with app.state.db.sessions.begin() as session:
            (await session.get(Conversation, cid)).legacy = True
            for index, identifier in enumerate(("old-earlier", task_id)):
                session.add(
                    Task(
                        id=identifier,
                        root_id=identifier,
                        owner_id=owner,
                        request_id=identifier,
                        conversation_id=cid,
                        definition={},
                        prompt=identifier,
                        status="completed",
                        created_at=f"2026-01-01T00:00:0{index}+00:00",
                        messages=[
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "EARLIER_DISPLAY_HISTORY"
                                        if index == 0
                                        else "SELECTED_DISPLAY_HISTORY",
                                    }
                                ],
                            }
                        ],
                    )
                )
        before = {path: path.read_bytes() for path in store.rglob("*.jsonl")}
        response = await client.post(f"/api/conversations/{cid}/fork")
        assert response.status_code == 201, response.text
        child_id = response.json()["id"]
        child = (await client.get(f"/api/conversations/{child_id}")).json()
        displayed = json.dumps(child["messages"])
        assert "SELECTED_DISPLAY_HISTORY" in displayed
        assert "EARLIER_DISPLAY_HISTORY" not in displayed
        async with app.state.db.sessions() as session:
            fork = await session.get(Conversation, child_id)
            assert fork.session_fork["sessionId"] == task_id
            assert fork.session_fork["source_task"] == task_id
            assert "更早的独立任务未合并" in fork.history_notice
        assert {path: path.read_bytes() for path in store.rglob("*.jsonl")} == before


async def run_probe(app, root, scenario):
    runtime = app.state.manager.settings.runtime_dir
    fixture = Path(__file__).parent / "fixtures" / "native_session_probe.mjs"
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(fixture),
        str(runtime),
        str(root),
        scenario,
        cwd=runtime,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(proc.communicate(), 30)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, error.decode() + output.decode()
    return json.loads(output)


async def test_worker_waits_for_durable_scope_ack_before_admitting_input(app, tmp_path):
    runtime = app.state.manager.settings.runtime_dir
    store = tmp_path / "scope-sessions"
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(runtime / "task-worker.mjs"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    config = {
        "task": "scope-task",
        "sessionId": "scope-session",
        "root": str(tmp_path / "scope-task"),
        "persistenceRoot": str(store),
        "version": "scope-probe",
        "prompt": "Must remain unadmitted until scope persistence succeeds",
        "promptParts": [],
        "skills": [],
        "tools": [],
        "reasoning": "default",
        "web": False,
        "model": {
            "provider": "project",
            "id": "probe",
            "api": "openai-completions",
            "base_url": "invalid://no-network",
        },
        "key": "unused-test-key",
    }
    try:
        proc.stdin.write((json.dumps({"config": config}) + "\n").encode())
        await proc.stdin.drain()
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), 10)
            assert line, "Worker exited before announcing its durable scope"
            packet = json.loads(line)
            assert packet["type"] in ("event", "scope"), packet
            if packet["type"] == "scope":
                break
        assert packet["sessionId"] == config["sessionId"]
        assert packet["startSeq"] >= 0
        reader = await asyncio.create_subprocess_exec(
            "node",
            str(runtime / "observe-session.mjs"),
            str(store),
            config["sessionId"],
            "0",
            "1000",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            output, error = await asyncio.wait_for(reader.communicate(), 10)
        finally:
            if reader.returncode is None:
                reader.kill()
                await reader.wait()
        assert reader.returncode == 0, error.decode()
        persisted = json.loads(output)
        assert persisted["available"]
        assert not {
            "user/message",
            "request/header",
            "assistant/message",
            "assistant/attempt",
            "tool/call",
        }.intersection(event["type"] for event in persisted["events"])
        proc.stdin.write(
            (
                json.dumps(
                    {"id": packet["id"], "error": "Scope intentionally rejected"}
                )
                + "\n"
            ).encode()
        )
        await proc.stdin.drain()
        remaining, error = await asyncio.wait_for(proc.communicate(), 10)
        assert proc.returncode != 0
        packets = [json.loads(line) for line in remaining.splitlines()]
        assert any(item["type"] == "failure" for item in packets)
        assert not any(item["type"] in ("stream", "tool", "result") for item in packets)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


@pytest.mark.parametrize(
    "scenario",
    [
        "native-history",
        "stopped-history",
        "failed-history",
        "admitted-gap",
        "queued-gap",
        "claimed-gap",
        "consumed-gap",
        "completed-gap",
        "dependency-continuation",
        "execution-continuation",
        "execution-ready",
        "execution-error",
        "execution-unknown",
        "predecessor-inbox",
        "question-isolation",
        "question-answer",
        "question-timeout",
        "question-policy",
        "question-policy-recovery",
        "child-isolation",
        "native-fork",
    ],
)
async def test_official_dsh_native_session_contract(app, tmp_path, scenario):
    result = await run_probe(app, tmp_path / "native-probe", scenario)
    assert result["scenario"] == scenario
    assert result["passed"] is True
