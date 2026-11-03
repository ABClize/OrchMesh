"""Opt-in local real-model/DBOS acceptance; interrupts only its own bound worker.

Run from the repository with the server environment, after confirming the local
API is idle. Requires --interrupt-worker. Test conversations and reports remain.
"""

import argparse
import asyncio
import hashlib
import json
import os
import signal
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from dbos import DBOSClient
from sqlalchemy import select

from orchmesh.config import Settings
from orchmesh.platform import sessions
from orchmesh.storage import Conversation, Database, Task

ACTIVE_TASKS = ("queued", "running", "waiting")
ACTIVE_WORKFLOWS = ["ENQUEUED", "PENDING", "DELAYED"]


class AcceptanceError(RuntimeError):
    """Fixed diagnostic code; never serialize credentials or provider errors."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise AcceptanceError(code)


def message_text(message: dict) -> str:
    return "".join(
        block.get("text", "")
        for block in message.get("content", [])
        if block.get("type") == "text"
    )


def assistant_text(messages: list[dict]) -> str:
    return "\n".join(
        message_text(message)
        for message in messages
        if message.get("role") == "assistant"
    )


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    per_run = path.with_name(f"recovery-{report['run_id']}.json")
    for target in (per_run, path):
        temporary = target.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as output:
            os.chmod(temporary, 0o600)
            output.write(text)
        temporary.replace(target)


def worker_identity(
    pid: int, runtime: Path, root: Path, session_id: str
) -> dict | None:
    """Require the actual Node worker, process birth tick, and Session-owned FD."""
    proc = Path("/proc") / str(pid)
    try:
        argv = [
            item.decode()
            for item in (proc / "cmdline").read_bytes().split(b"\0")
            if item
        ]
        if not argv or Path(argv[0]).name != "node":
            return None
        if len(argv) < 2 or argv[1] != str((runtime / "task-worker.mjs").resolve()):
            return None
        # /proc/PID/stat's command may contain spaces or parentheses.
        fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
        birth_tick = fields[19]
        prefix = str(root.resolve()) + os.sep
        matches = []
        for entry in (proc / "fd").iterdir():
            try:
                target = os.readlink(entry).removesuffix(" (deleted)")
            except OSError:
                continue
            if target.startswith(prefix) and session_id in target:
                matches.append(entry.name)
        if not matches:
            return None
        return {"pid": pid, "birth_tick": birth_tick, "session_fd_numbers": matches}
    except (OSError, UnicodeError, IndexError):
        return None


def bound_workers(runtime: Path, root: Path, session_id: str) -> list[dict]:
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdecimal():
            identity = worker_identity(int(entry.name), runtime, root, session_id)
            if identity is not None:
                found.append(identity)
    return found


async def task_row(db: Database, task_id: str) -> Task:
    async with db.sessions() as session:
        task = await session.get(Task, task_id)
        require(task is not None, "acceptance_task_missing")
        return task


async def assert_idle(db: Database, client: DBOSClient, allowed: str | None) -> dict:
    async with db.sessions() as session:
        active = list(
            await session.scalars(select(Task.id).where(Task.status.in_(ACTIVE_TASKS)))
        )
    workflows = await client.list_workflows_async(
        status=ACTIVE_WORKFLOWS,
        application_name="orchmesh",
        load_input=False,
        load_output=False,
    )
    workflow_ids = [workflow.workflow_id for workflow in workflows]
    expected = set() if allowed is None else {allowed}
    require(set(active) <= expected, "unrelated_active_task")
    require(set(workflow_ids) <= expected, "unrelated_active_workflow")
    return {
        "active_task_count": len(active),
        "active_workflow_count": len(workflow_ids),
    }


async def api_json(client: httpx.AsyncClient, method: str, path: str, **kwargs):
    response = await client.request(method, path, **kwargs)
    require(response.is_success, "local_api_request_failed")
    return response.json()


async def wait_completed(db: Database, task_id: str, timeout: int) -> Task:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        task = await task_row(db, task_id)
        if task.status not in ACTIVE_TASKS:
            require(task.status == "completed", "acceptance_task_not_completed")
            require(task.session_end_seq is not None, "completed_range_not_sealed")
            return task
        await asyncio.sleep(0.5)
    raise AcceptanceError("acceptance_completion_timed_out")


async def native_events(settings: Settings, task: Task) -> list[dict]:
    root, identifier = sessions.binding(settings, task)
    result = await sessions.read(settings, root, identifier)
    return result.events if result.available else []


def open_native_turn(events: list[dict]) -> bool:
    opened = None
    for event in events:
        if event["type"] == "turn/start":
            opened = event["data"]["turn"]
        elif event["type"] == "turn/end" and event["data"]["turn"] == opened:
            opened = None
    return opened is not None


async def run(
    settings: Settings, db: Database, dbos: DBOSClient, report: dict, timeout: int
):
    await assert_idle(db, dbos, None)
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{settings.port}", timeout=30
    ) as client:
        token = await api_json(
            client,
            "POST",
            "/api/login/access-token",
            data={
                "username": settings.bootstrap_admin_email,
                "password": settings.bootstrap_admin_password.get_secret_value(),
            },
        )
        client.headers["Authorization"] = "Bearer " + token["access_token"]
        conversation = await api_json(client, "POST", "/api/conversations", json={})
        cid = conversation["id"]
        report["conversation_id"] = cid
        await api_json(
            client,
            "PATCH",
            f"/api/conversations/{cid}",
            json={
                "title": "原生 Session 验收：worker 中断恢复 " + report["run_id"][:8]
            },
        )
        marker = "NATIVE_SESSION_" + uuid.uuid4().hex.upper()
        prompt = (
            "This is a harmless acceptance conversation. Use no tools or delegation, "
            "and do not read or write long-term memory. Write about 600 English "
            "words describing a peaceful imaginary garden through the four seasons. "
            "Use prose, without research or file operations. Keep the following "
            f"arbitrary marker in this conversation only: {marker}. End your response "
            "with that exact marker on its own line."
        )
        admitted = await api_json(
            client,
            "POST",
            f"/api/conversations/{cid}/runs",
            json={"text": prompt, "request_id": "native-recovery-" + report["run_id"]},
        )
        task_id = admitted["id"]
        report["task_id"] = task_id
        input_id = f"orchmesh:task:{task_id}:input"
        deadline = time.monotonic() + min(timeout, 60)
        binding = None
        before = []
        while time.monotonic() < deadline:
            task = await task_row(db, task_id)
            if task.status not in ACTIVE_TASKS:
                break
            if task.session_id and task.session_start_seq is not None:
                before = await native_events(settings, task)
                require(
                    not any(e["type"] == "tool/call" for e in before),
                    "unexpected_tool_call",
                )
                got_input = any(
                    e["type"] == "user/message" and e["data"]["id"] == input_id
                    for e in before
                )
                got_step = any(e["type"] == "step/start" for e in before)
                if got_input and got_step and open_native_turn(before):
                    root, sid = sessions.binding(settings, task)
                    candidates = bound_workers(settings.runtime_dir, root, sid)
                    if len(candidates) == 1:
                        binding = candidates[0]
                        break
            await asyncio.sleep(0.15)
        if binding is None:
            report.update(
                status="not_interrupted", failure_code="no_safe_live_worker_binding"
            )
            return
        report["session_id"] = task.session_id
        report["native_checkpoint"] = {
            "original_user_id": input_id,
            "original_admitted": True,
            "step_started": True,
            "persisted_count": before[-1]["seq"] + 1,
        }
        require(
            hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"),
            "pidfd_unavailable",
        )
        pidfd = os.pidfd_open(binding["pid"])
        try:
            # Check every active Task and DBOS workflow again immediately before
            # signalling, then bind the exact process birth and Session FD again.
            report["pre_interrupt_activity"] = await assert_idle(db, dbos, task_id)
            current = await task_row(db, task_id)
            require(current.status in ACTIVE_TASKS, "worker_finished_before_interrupt")
            current_binding = worker_identity(
                binding["pid"], settings.runtime_dir, root, sid
            )
            require(current_binding is not None, "worker_binding_lost")
            require(
                current_binding["birth_tick"] == binding["birth_tick"],
                "worker_pid_reused",
            )
            signal.pidfd_send_signal(pidfd, signal.SIGKILL)
            report["interrupted_worker"] = binding
        finally:
            os.close(pidfd)
        first = await wait_completed(db, task_id, timeout)
        require(first.session_id == report["session_id"], "recovery_session_changed")
        first_events = await native_events(settings, first)
        require(
            sum(
                e["type"] == "user/message" and e["data"]["id"] == input_id
                for e in first_events
            )
            == 1,
            "original_native_input_duplicated",
        )
        require(
            not any(e["type"] == "tool/call" for e in first_events),
            "unexpected_tool_call",
        )
        async with db.sessions() as session:
            tasks = list(
                await session.scalars(
                    select(Task.id).where(Task.conversation_id == cid)
                )
            )
            stored_conversation = await session.get(Conversation, cid)
            require(tasks == [task_id], "recovery_created_another_task")
            require(
                stored_conversation.session_id == first.session_id,
                "conversation_session_changed",
            )
        require(
            marker in assistant_text(first.messages), "recovered_answer_missing_marker"
        )
        first_messages_hash = digest(first.messages)
        first_end = first.session_end_seq
        report["recovery"] = {
            "same_task": True,
            "same_session": True,
            "original_input_admissions": 1,
            "task_status": first.status,
            "range": [first.session_start_seq, first_end],
            "assistant_word_count": len(assistant_text(first.messages).split()),
            "interrupted_turns": sum(
                e["type"] == "turn/end" and e["data"]["reason"]["kind"] == "interrupted"
                for e in first_events
            ),
        }
        followup_prompt = (
            "Without using any tool or long-term memory, reply with only the exact "
            "arbitrary marker from my previous instruction in this conversation. "
            "Do not repeat the garden prose or add any explanation."
        )
        following = await api_json(
            client,
            "POST",
            f"/api/conversations/{cid}/runs",
            json={
                "text": followup_prompt,
                "request_id": "native-followup-" + report["run_id"],
            },
        )
        next_id = following["id"]
        report["followup_task_id"] = next_id
        require(next_id != task_id, "followup_reused_task")
        second = await wait_completed(db, next_id, timeout)
        require(second.session_id == first.session_id, "followup_session_changed")
        require(second.session_start_seq >= first_end, "task_ranges_overlap")
        require(
            assistant_text(second.messages).strip() == marker,
            "followup_marker_mismatch",
        )
        retained = await task_row(db, task_id)
        require(retained.session_end_seq == first_end, "old_task_end_moved")
        require(
            digest(retained.messages) == first_messages_hash,
            "old_task_messages_changed",
        )
        require(prompt not in json.dumps(second.messages), "prior_task_messages_leaked")
        root, sid = sessions.binding(settings, second)
        first_slice = await sessions.read(
            settings,
            root,
            sid,
            first.session_start_seq,
            first_end - first.session_start_seq,
        )
        second_slice = await sessions.read(
            settings,
            root,
            sid,
            second.session_start_seq,
            second.session_end_seq - second.session_start_seq,
        )
        next_input = f"orchmesh:task:{next_id}:input"
        require(
            not any(
                e["type"] == "user/message" and e["data"]["id"] == next_input
                for e in first_slice.events
            ),
            "first_range_contains_followup",
        )
        require(
            not any(
                e["type"] == "user/message" and e["data"]["id"] == input_id
                for e in second_slice.events
            ),
            "followup_range_contains_original",
        )
        require(
            not any(e["type"] == "tool/call" for e in second_slice.events),
            "unexpected_followup_tool_call",
        )
        report["followup"] = {
            "new_task": True,
            "same_session": True,
            "marker_recalled": True,
            "task_ranges_isolated": True,
            "old_task_messages_unchanged": True,
            "range": [second.session_start_seq, second.session_end_seq],
        }
        report["status"] = "passed"


async def main(timeout: int) -> int:
    settings = Settings()
    report_path = (
        settings.data_dir / "acceptance/native-sessions-20261102/recovery.json"
    )
    report = {
        "run_id": uuid.uuid4().hex,
        "started_at": datetime.now(UTC).isoformat(),
        "status": "running",
        "worker_interrupt_opt_in": True,
    }
    db = Database(settings)
    dbos = None
    try:
        dbos = await asyncio.to_thread(
            DBOSClient,
            system_database_url=settings.database_url,
            application_name="orchmesh",
            retry_connection_errors=False,
            observability_query_timeout_sec=10,
        )
        await run(settings, db, dbos, report, timeout)
    except AcceptanceError as error:
        report.update(status="failed", failure_code=str(error))
    except Exception as error:
        report.update(
            status="failed",
            failure_code="acceptance_runtime_error",
            error_type=type(error).__name__,
        )
    finally:
        report["finished_at"] = datetime.now(UTC).isoformat()
        write_report(report_path, report)
        if dbos is not None:
            await asyncio.to_thread(dbos.destroy)
        await db.engine.dispose()
    print(
        json.dumps(
            {
                "status": report["status"],
                "report": str(report_path),
                "conversation_id": report.get("conversation_id"),
                "task_id": report.get("task_id"),
                "failure_code": report.get("failure_code"),
            }
        )
    )
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interrupt-worker", action="store_true")
    parser.add_argument("--timeout", type=int, default=180)
    arguments = parser.parse_args()
    if not arguments.interrupt_worker:
        parser.error(
            "requires --interrupt-worker; creates real-model test data "
            "and SIGKILLs only its bound worker"
        )
    if not 1 <= arguments.timeout <= 180:
        parser.error("--timeout must be between 1 and 180 seconds")
    raise SystemExit(asyncio.run(main(arguments.timeout)))
