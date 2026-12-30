from contextlib import aclosing
from datetime import timedelta

import pytest
from conftest import authenticated
from test_task_coordination import series
from test_workflow_studio import DRAFTS
from test_workflows import run_step

from orchmesh.platform import lifecycle, workflow_runtime


@pytest.mark.parametrize(
    "month,approve,outcome",
    [
        (11, None, "succeeded"),
        (12, True, "succeeded"),
        (12, False, "failed"),
        (12, "expire", "failed"),
        (12, "stop", "cancelled"),
    ],
)
async def test_conditional_owner_review(app, month, approve, outcome):
    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, _ = await series(app, client, 0)
        flow = {
            "name": "经营核对",
            "nodes": [
                {
                    "id": "start",
                    "name": "月份",
                    "operation": "input",
                    "inputs": {"month": "integer", "report": "text"},
                },
                {
                    "id": "gate",
                    "name": "十二月",
                    "operation": "condition",
                    "operator": ">",
                    "threshold": 11,
                    "fields": {"value": "start.month"},
                },
                {
                    "id": "review",
                    "name": "核对月报",
                    "operation": "human",
                    "fields": {
                        "report": "start.report",
                        "required": "gate.partial",
                        "month": "start.month",
                    },
                },
                {
                    "id": "end",
                    "name": "交付",
                    "operation": "output",
                    "fields": {"report": "review.advice", "checked": "review.reviewed"},
                },
            ],
        }
        doc = (await client.post(DRAFTS, json=flow)).raise_for_status().json()
        tid = (
            (
                await client.post(
                    DRAFTS + "/" + doc["id"] + "/trials",
                    json={
                        "revision": 1,
                        "request_id": "check",
                        "inputs": {"month": month, "report": "月报草稿"},
                    },
                )
            )
            .raise_for_status()
            .json()["id"]
        )
        path = "/api/tasks/" + tid
        pid = await run_step(service, tid)
        if approve is not None:
            task = (await client.get(path)).json()
            assert task["status"] == "waiting"
            (card,) = task["actions"]
            assert card["kind"] == "workflow_review" and card["report"] == "月报草稿"
            assert card["context"] == {"month": 12}
            body = {
                "call_id": card["call_id"],
                "pause_id": pid,
                "answer": {"kind": "approval", "approved": approve is not False},
            }
            assert (await other.post(path + "/answers", json=body)).status_code == 404
            if approve == "stop":
                async with service.db.sessions.begin() as session:
                    waiting = await lifecycle.locked_task(session, tid)
                    await lifecycle.stop_tree(session, service, waiting)
                async with service.db.sessions.begin() as session:
                    await lifecycle.confirm_stop(session, service, tid)
            else:
                if approve == "expire":
                    async with service.db.sessions.begin() as session:
                        waiting = await lifecycle.locked_task(session, tid)
                        (action,) = await lifecycle.actions(session, waiting)
                        action.deadline = await lifecycle.clock(session) - timedelta(
                            seconds=1
                        )
                else:
                    (await client.post(path + "/answers", json=body)).raise_for_status()
                async with service.db.sessions.begin() as session:
                    resume = await lifecycle.advance(session, service, tid, pid)
                async with service.db.sessions.begin() as session:
                    await workflow_runtime.advance(
                        session, service, resume.token, answers=resume.results
                    )
        detail = (await client.get(path)).json()
        assert detail["status"] == outcome
        assert not detail["actions"]
        review = next(s for s in detail["workflow_steps"] if s["id"] == "review")
        assert review["review_required"] == (month == 12)
        if outcome == "succeeded":
            assert detail["workflow_steps"][-1]["output"] == {
                "report": "月报草稿",
                "checked": bool(approve),
            }
