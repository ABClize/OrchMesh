"""Task boundaries survive child teardown and failed terminal finalization."""

import inspect
import json
import uuid
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated

import orchmesh.platform.engine as engine_module
import orchmesh.platform.session_forks as fork_module
from orchmesh.config import ModelProfile
from orchmesh.platform.sessions import SessionLog
from orchmesh.storage import Conversation, Task


def configure(app, monkeypatch):
    manager = app.state.manager
    manager.settings.models = [
        ModelProfile(
            key="lifecycle-test",
            name="Lifecycle test",
            id="test-model",
            base_url="https://example.invalid/v1",
            api_key="unused-test-key",
            reasoning_efforts={},
        )
    ]
    manager.client = Mock()
    monkeypatch.setattr(engine_module, "_engine", manager)
    monkeypatch.setattr(manager.sandboxes, "release", AsyncMock())
    return manager


def persisted_events(start=5):
    data = [
        ("turn/start", {"turn": 1}),
        ("step/start", {"turn": 1, "step": 1}),
        (
            "assistant/message",
            {
                "turn": 1,
                "step": 1,
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Persisted output"}],
                },
            },
        ),
        ("step/end", {"turn": 1, "step": 1}),
        ("turn/end", {"turn": 1, "reason": {"kind": "completed"}}),
    ]
    return [
        {"seq": start + i, "time": 100 + i, "type": kind, "data": value}
        for i, (kind, value) in enumerate(data)
    ]


async def admit(manager, client, text="Work", request_id="lifecycle-first"):
    owner = uuid.UUID((await client.get("/api/me")).json()["id"])
    cid = (await client.post("/api/conversations")).json()["id"]
    return owner, cid, await manager.admit(owner, cid, text, request_id)


async def test_terminal_range_includes_disposal_events_after_child_exit(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, task_id = await admit(manager, client)
        events = persisted_events()

        class Input:
            config = None

            def write(self, value):
                packet = json.loads(value)
                if "config" in packet:
                    self.config = packet["config"]

            async def drain(self):
                pass

        class Output:
            async def __aiter__(self):
                config = process.stdin.config
                yield (
                    json.dumps(
                        {
                            "type": "scope",
                            "id": "scope:" + task_id,
                            "sessionId": config["sessionId"],
                            "startSeq": 5,
                        }
                    )
                    + "\n"
                ).encode()
                yield (
                    json.dumps(
                        {
                            "type": "result",
                            "phase": "completed",
                            "reason": "completed",
                            "events": events.copy(),
                            "endSeqExclusive": 10,
                        }
                    )
                    + "\n"
                ).encode()

        class Process:
            returncode = None
            stdin = Input()
            stdout = Output()
            stderr = Mock(read=AsyncMock(return_value=b""))

            async def wait(self):
                # Worker emits result before disposing its DSH composition.
                events.append(
                    {
                        "seq": 10,
                        "time": 110,
                        "type": "request/context",
                        "data": {"provider": "test", "model": "teardown"},
                    }
                )
                self.returncode = 0
                return self.returncode

        process = Process()
        monkeypatch.setattr(
            engine_module.asyncio,
            "create_subprocess_exec",
            AsyncMock(return_value=process),
        )

        async def physical_read(settings, root, session_id, offset, length=None):
            assert process.returncode == 0
            assert task_id in manager.live
            assert offset == 5
            assert length is None
            return SessionLog(available=True, count=None, events=events.copy())

        monkeypatch.setattr(engine_module, "read_session", physical_read)

        async def release(identifier):
            assert identifier == task_id and process.returncode == 0
            assert task_id not in manager.live

        monkeypatch.setattr(manager.sandboxes, "release", release)
        result = await manager.run(task_id, False, None)
        assert result["endSeqExclusive"] == 11
        assert result["events"][-1]["type"] == "request/context"
        assert task_id not in manager.live
        await inspect.unwrap(engine_module.publish)(task_id, result)
        async with manager.db.sessions() as session:
            task = await session.get(Task, task_id)
            assert task.status == "completed"
            assert task.session_start_seq == 5 and task.session_end_seq == 11
            assert task.messages[0]["content"][0]["text"] == "Persisted output"


@pytest.mark.parametrize("stopped", [False, True])
async def test_failure_seals_native_output_and_preserves_stop_intent(
    app, monkeypatch, stopped
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        _, _, task_id = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.status = "stopped" if stopped else "running"
            task.session_start_seq = 5
        monkeypatch.setattr(
            engine_module,
            "read_session",
            AsyncMock(
                return_value=SessionLog(
                    available=True, count=None, events=persisted_events()
                )
            ),
        )
        await inspect.unwrap(engine_module.mark_failed)(task_id)
        async with manager.db.sessions() as session:
            task = await session.get(Task, task_id)
            assert task.status == ("stopped" if stopped else "failed")
            assert task.error is None if stopped else task.error
            assert task.session_end_seq == 10
            assert task.messages[0]["content"][0]["text"] == "Persisted output"


async def test_failed_stop_seal_blocks_followup_until_successful_reconciliation(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, task_id = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, task_id)
            task.status = "waiting"
            task.session_start_seq = 5
        reader = AsyncMock(
            side_effect=RuntimeError("Session log temporarily unavailable")
        )
        monkeypatch.setattr(engine_module, "read_session", reader)
        monkeypatch.setattr(engine_module.DBOS, "cancel_workflow_async", AsyncMock())
        with pytest.raises(RuntimeError, match="temporarily unavailable"):
            await manager.stop(owner, cid)
        assert task_id not in manager.live
        async with manager.db.sessions() as session:
            stopped = await session.get(Task, task_id)
            assert stopped.status == "stopped" and stopped.session_end_seq is None
            session_id = stopped.session_id
        blocked = await client.post(
            f"/api/conversations/{cid}/runs",
            json={"text": "Next", "request_id": "lifecycle-next"},
        )
        assert blocked.status_code == 503, blocked.text
        assert manager.client.enqueue_in_transaction.call_count == 1
        reader.side_effect = None
        reader.return_value = SessionLog(
            available=True, count=None, events=persisted_events()
        )
        accepted = await client.post(
            f"/api/conversations/{cid}/runs",
            json={"text": "Next", "request_id": "lifecycle-next"},
        )
        assert accepted.status_code == 202, accepted.text
        async with manager.db.sessions() as session:
            stopped = await session.get(Task, task_id)
            following = await session.get(Task, accepted.json()["id"])
            assert stopped.status == "stopped" and stopped.session_end_seq == 10
            assert stopped.workspace_cleaned_at
            assert following.session_id == session_id
        assert manager.client.enqueue_in_transaction.call_count == 2


async def test_fork_of_undispatched_stop_inherits_prior_sealed_native_prefix(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner, cid, first_id = await admit(manager, client)
        async with manager.db.sessions.begin() as session:
            first = await session.get(Task, first_id)
            first.status = "completed"
            first.session_start_seq, first.session_end_seq = 0, 5
            first.created_at = "2026-01-01T00:00:00+00:00"
            first.messages = [
                {"role": "assistant", "content": [{"type": "text", "text": "EARLIER"}]}
            ]
            session_id = first.session_id
        stopped_id = await manager.admit(owner, cid, "Never dispatched", "stop-queued")
        async with manager.db.sessions.begin() as session:
            stopped = await session.get(Task, stopped_id)
            stopped.status = "stopped"
            stopped.session_end_seq = 0
            stopped.created_at = "2026-01-01T00:00:01+00:00"
        future_id = await manager.admit(owner, cid, "Later", "future-task")
        async with manager.db.sessions.begin() as session:
            future = await session.get(Task, future_id)
            future.status = "completed"
            future.session_start_seq, future.session_end_seq = 5, 10
            future.created_at = "2026-01-01T00:00:02+00:00"
            future.messages = [
                {"role": "assistant", "content": [{"type": "text", "text": "FUTURE"}]}
            ]
        reader = AsyncMock(
            return_value=SessionLog(
                available=True, count=None, events=persisted_events(start=0)
            )
        )
        monkeypatch.setattr(fork_module, "read", reader)
        response = await client.post(
            f"/api/conversations/{cid}/fork", json={"source_task_id": stopped_id}
        )
        assert response.status_code == 201, response.text
        child_id = response.json()["id"]
        async with manager.db.sessions() as session:
            child = await session.get(Conversation, child_id)
            assert child.session_fork["sessionId"] == session_id
            assert child.session_fork["boundary"] == 4
        assert reader.await_args.args[2:] == (session_id, 0, 5)
        child = (await client.get(f"/api/conversations/{child_id}")).json()
        assert "EARLIER" in json.dumps(child["messages"])
        assert "FUTURE" not in json.dumps(child["messages"])


async def test_missing_old_native_log_fork_displays_only_selected_sql_prefix(
    app, monkeypatch
):
    manager = configure(app, monkeypatch)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        async with manager.db.sessions.begin() as session:
            for index, name in enumerate(("SELECTED", "LATER")):
                session.add(
                    Task(
                        id=name,
                        root_id=name,
                        owner_id=owner,
                        request_id=name,
                        conversation_id=cid,
                        prompt=name,
                        definition={},
                        status="completed",
                        created_at=f"2026-01-01T00:00:0{index}+00:00",
                        messages=[
                            {
                                "role": "user",
                                "content": [{"type": "text", "text": name}],
                            }
                        ],
                    )
                )
        monkeypatch.setattr(
            fork_module,
            "read",
            AsyncMock(return_value=SessionLog(available=False, count=0, events=[])),
        )
        response = await client.post(
            f"/api/conversations/{cid}/fork", json={"source_task_id": "SELECTED"}
        )
        assert response.status_code == 201, response.text
        child_id = response.json()["id"]
        child = (await client.get(f"/api/conversations/{child_id}")).json()
        assert "SELECTED" in json.dumps(child["messages"])
        assert "LATER" not in json.dumps(child["messages"])
        assert "仅供查看" in child["history_notice"]
