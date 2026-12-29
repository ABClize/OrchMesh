"""Task settlement, live occupancy and DBOS completion are distinct observations."""

import uuid
from contextlib import aclosing
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import authenticated
from dbos import WorkflowStatus
from scenarios import task_row

from orchmesh.storage import (
    Operation,
    PendingAction,
    SandboxBinding,
    Task,
    User,
    now_utc,
)


def workflow(tid, status="PENDING"):
    w = WorkflowStatus()
    w.workflow_id = tid
    w.name = "close_tasks" if tid.startswith("close/") else "execute_task"
    w.status = status
    w.app_version = None
    w.updated_at = 1  # Long waits are healthy. This timestamp is not a heartbeat.
    w.error = ValueError("PRIVATE_EXCEPTION")
    return w


@pytest.fixture
async def runtime(app):
    async with aclosing(await authenticated(app)) as admin:
        owner = uuid.UUID((await admin.get("/api/me")).json()["id"])
        assert (await admin.get("/api/admin/runtime")).status_code == 403
        manager = app.state.manager
        async with manager.db.sessions.begin() as db:
            (await db.get(User, owner)).is_superuser = True
        manager.client = Mock()
        read = manager.client.list_workflows_async = AsyncMock(return_value=[])

        def task(tid, outcome=None, **kw):
            return task_row(
                owner,
                tid if "root" not in kw else kw["root"],
                tid=tid,
                outcome=outcome,
                prompt="PRIVATE_INPUT",
                summary="PRIVATE_OUTPUT",
                **kw,
            )

        async def get(**params):
            response = await admin.get("/api/admin/runtime", params=params)
            assert response.status_code == 200, response.text
            assert "PRIVATE" not in response.text
            return response.json()

        yield task, get, read


async def test_only_current_visible_page_and_no_workflow_payloads(app, runtime):
    task, get, read = runtime
    hidden = task("hidden", "succeeded")
    hidden.admin_hidden_at = now_utc()
    async with app.state.db.sessions.begin() as db:
        db.add_all([task("import", "succeeded", legacy=True), hidden])
        db.add_all([task(f"t{i}", "succeeded") for i in range(51)])
    assert (await get())["total"] == 0
    assert (await get(scope="all", task_id="hidden"))["items"] == []
    assert (await get(scope="all", offset=51))["items"] == []
    read.assert_not_awaited()
    page = await get(scope="all")
    assert page["total"] == 51 and len(page["items"]) == 50
    assert all(row["severity"] == "notice" for row in page["items"])
    read.assert_awaited_once_with(
        workflow_ids=sorted(t["task_id"] for t in page["items"]),
        name=["execute_task", "close_tasks"],
        application_name="orchmesh",
        load_input=False,
        load_output=False,
    )


async def test_wait_is_current_batch_and_deadlines_are_not_workflow_errors(
    app, runtime
):
    task, get, read = runtime
    waiting = task("wait")
    waiting.pause_id = "now"
    async with app.state.db.sessions.begin() as db:
        db.add(waiting)
        for i, kind in enumerate(["approval", "question", "question", "review"]):
            db.add(
                PendingAction(
                    task_id="wait",
                    call_id=str(i),
                    kind=kind,
                    payload={"secret": "PRIVATE"},
                    pause_id="old" if i == 3 else "now",
                    deadline=now_utc() + timedelta(seconds=-30 if i == 3 else 300),
                )
            )
    read.return_value = [workflow("wait")]
    (row,) = (await get())["items"]
    assert row["pending"] == {"question": 2, "approval": 1}
    assert row["severity"] == "normal" and "审批" in row["summary"]
    async with app.state.db.sessions.begin() as db:
        action = await db.get(PendingAction, ("wait", "now", "0"))
        action.deadline = now_utc() - timedelta(seconds=1)
    (row,) = (await get())["items"]
    assert row["severity"] == "notice" and "到期" in row["summary"]


async def test_workflow_failure_does_not_rewrite_task_or_receipt(app, runtime):
    task, get, read = runtime
    async with app.state.db.sessions.begin() as db:
        db.add(task("run"))
        db.add(
            Operation(
                task_id="run",
                operation_id="PRIVATE_OP",
                tool="PRIVATE_TOOL",
                writer_epoch=1,
                effect_ref="PRIVATE",
            )
        )
    for state in (
        "ERROR",
        "SUCCESS",
        "CANCELLED",
        "MAX_RECOVERY_ATTEMPTS_EXCEEDED",
        "SUSPENDED",
        None,
    ):
        read.return_value = [workflow("run", state)] if state else []
        (row,) = (await get())["items"]
        assert row["status"] == "running" and row["severity"] == "warning"
        if state == "MAX_RECOVERY_ATTEMPTS_EXCEEDED":
            assert "耗尽" in row["summary"] and row["operation"] == "unknown"
    read.return_value = [workflow("run")]
    async with app.state.manager.model_run("run"):
        (row,) = (await get())["items"]
        assert row["model_active"] and row["operation"] == "pending"
        assert row["severity"] == "normal"
    assert all(
        call[0] == "list_workflows_async"
        for call in app.state.manager.client.mock_calls
    )


async def test_ancestor_stop_even_off_page_and_overlapping_cleanup(app, runtime):
    task, get, read = runtime
    root = task("root")
    child = task("child", root="root", parent="root")
    root.stop_requested_at = child.stop_requested_at = now_utc()
    async with app.state.db.sessions.begin() as db:
        db.add_all([root, child])
        db.add(
            SandboxBinding(
                task_id="child",
                generation=1,
                creation_key="PRIVATE_BOX",
                evidence={"closing": True, "policy": "PRIVATE"},
            )
        )
    read.return_value = [workflow("child", "CANCELLED"), workflow("close/root")]
    (row,) = (await get(task_id="child"))["items"]
    assert row["sandbox"] == "closing" and row["severity"] == "notice"
    assert row["closing"][0]["id"] == "close/root"
    assert "退出" in row["summary"]
    read.return_value.append(workflow("close/root/child", "ERROR"))
    (row,) = (await get(task_id="child"))["items"]
    assert row["severity"] == "warning" and "停止工作流出错" in row["summary"]
    assert [w["id"] for w in row["closing"]] == ["close/root/child"]
    read.return_value[2].status = "PENDING"
    read.return_value.append(workflow("close/child", "ERROR"))
    (row,) = (await get(task_id="child"))["items"]
    assert row["severity"] == "notice"
    assert [w["id"] for w in row["closing"]] == ["close/child", "close/root/child"]
    read.return_value[2].status = "MAX_RECOVERY_ATTEMPTS_EXCEEDED"
    (row,) = (await get(task_id="child"))["items"]
    assert row["severity"] == "warning" and "停止" in row["summary"]
    async with app.state.db.sessions() as db:
        assert (await db.get(SandboxBinding, ("child", 1))).released_at is None
        assert (await db.get(Task, "child")).status == "cancelling"


async def test_business_failure_can_be_a_successful_workflow(app, runtime):
    task, get, read = runtime
    async with app.state.db.sessions.begin() as db:
        db.add_all(
            [
                task("failed", "failed"),
                task("fresh", "succeeded"),
                task("old", "succeeded", created=now_utc() - timedelta(days=1)),
            ]
        )
    read.return_value = [
        workflow("failed", "SUCCESS"),
        workflow("fresh"),
        workflow("old"),
    ]
    rows = {r["task_id"]: r["severity"] for r in (await get(scope="all"))["items"]}
    assert rows == {"failed": "normal", "fresh": "notice", "old": "warning"}


async def test_unavailable_and_read_race_do_not_raise_false_alarms(app, runtime):
    task, get, read = runtime
    async with app.state.db.sessions.begin() as db:
        db.add(task("run"))
    read.side_effect = ConnectionError("PRIVATE_DSN")
    page = await get()
    assert not page["dbos_available"] and page["items"][0]["severity"] == "unavailable"

    async def settle(**kwargs):
        async with app.state.db.sessions.begin() as db:
            current = await db.get(Task, "run")
            current.outcome = "succeeded"
            current.finished_at = now_utc()
            current.resolution = {"summary": "PRIVATE"}
        return [workflow("run", "SUCCESS")]

    read.side_effect = settle
    (row,) = (await get())["items"]
    assert row["severity"] == "notice" and "刷新" in row["summary"]
    assert not (await get())["items"]


async def test_stop_can_win_after_execute_returned_or_before_it(app, runtime):
    task, get, read = runtime
    async with app.state.db.sessions.begin() as db:
        db.add(task("done", "cancelled"))
    read.return_value = [workflow("done", "SUCCESS"), workflow("close/done", "SUCCESS")]
    (row,) = (await get(scope="all"))["items"]
    assert row["severity"] == "normal"
    read.return_value[1].status = "ERROR"
    (row,) = (await get(scope="all"))["items"]
    assert row["severity"] == "warning" and "停止工作流" in row["summary"]


async def test_only_live_work_is_checked_against_current_version(app, runtime):
    task, get, read = runtime
    async with app.state.db.sessions.begin() as db:
        db.add_all([task("run"), task("past", "succeeded")])
    read.return_value = [workflow("run"), workflow("past", "SUCCESS")]
    for w in read.return_value:
        w.app_version = "orchmesh-v1"
    rows = {r["task_id"]: r for r in (await get(scope="all"))["items"]}
    assert rows["past"]["severity"] == "normal"
    assert rows["run"]["severity"] == "warning"
    assert "无法接手" in rows["run"]["summary"]


async def test_active_workflow_tool_is_not_a_model_request(app, runtime):
    task, get, read = runtime
    root = task("flow", version=None)
    root.workflow_version_id = "PRIVATE_VERSION"
    async with app.state.db.sessions.begin() as db:
        db.add(root)
    read.return_value = [workflow("flow")]
    async with app.state.manager.tool_run("flow"):
        (row,) = (await get())["items"]
        assert not row["model_active"] and "工具" in row["summary"]
