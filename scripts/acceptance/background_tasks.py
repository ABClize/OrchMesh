"""Dispatch two jobs, answer after a restart and return to the current chat head."""

import json
import secrets
import tempfile
import threading
from pathlib import Path

from harness import api, batch, call, model_server
from mcp_recovery import configure, journal, journal_env
from postgres import connect, database, until
from runtime_recovery import ask, submit


def respond(user, seen, body):
    if user.endswith("后台任务回报"):
        assert not body.get("tools")
        if "STOCK_31" in user:
            assert "BUDGET" in user
            return {"content": "STOCK_REVIEW"}
        assert "QUOTE_42" in user and "STOCK_REVIEW" in str(body)
        return {"content": "QUOTE_REVIEW"}
    if user.endswith("CONTINUE"):
        assert "QUOTE_REVIEW" in str(body)
        assert "后台任务回报" not in user
        return {"content": "OK"}
    if user.endswith("BUDGET"):
        return {"content": "BUDGET_OK"}
    for job in ("QUOTE", "STOCK"):
        if user.endswith("REQUEST_" + job):
            if job not in seen:
                return call(job, "start_background_task", task="JOB_" + job)
            assert json.loads(seen[job])["background"]
            return {"content": "SENT_" + job}
        if user.endswith("JOB_" + job):
            assert "REQUEST_" not in user
            assert "start_background_task" not in [
                tool["function"]["name"] for tool in body.get("tools", [])
            ]
            if "city" not in seen:
                return ask("city")
            assert ("East" if job == "QUOTE" else "West") in seen["city"]
            return {"content": "QUOTE_42" if job == "QUOTE" else "STOCK_31"}
    raise AssertionError(user[-100:])


def report_for(app, cid, job):
    def delivered():
        return next(t["reported_by"] for t in app.tasks(cid) if t["id"] == job)

    return until(delivered, "committed report")


def overlap(app, model):
    """Hold the foreground reply open until both worker transactions commit."""
    start = threading.Barrier(3, timeout=30)
    finish = threading.Event()

    def respond(user, seen, body):
        if user.endswith("后台任务回报"):
            assert "RESULT_A" in user and "RESULT_B" in user and "PONG" in str(body)
            return {"content": "BOTH_OK"}
        if user.endswith("CHECKIN"):
            start.wait()
            assert finish.wait(30)
            return {"content": "PONG"}
        if user.endswith("LAUNCH"):
            if "a" not in seen:
                return batch(
                    call("a", "start_background_task", task="WORK_A"),
                    call("b", "start_background_task", task="WORK_B"),
                )
            assert "b" in seen
            return {"content": "DISPATCHED"}
        assert user.endswith("WORK_A") or user.endswith("WORK_B")
        start.wait()
        return {"content": "RESULT_" + user[-1]}

    model.scenario = respond
    cid, first = app.start("LAUNCH", "dispatch")
    assert app.wait(cid, first)["result"] == "DISPATCHED"
    cid, chat = app.start("CHECKIN", "overlap-chat", cid)
    try:

        def ready():
            workers = [t for t in app.tasks(cid) if t["background_for"]]
            return (
                workers
                if len(workers) == 2
                and all(t["status"] == "succeeded" for t in workers)
                else None
            )

        workers = until(ready, "both workers settled", seconds=20)
        assert all(not item["reported_by"] for item in workers)
        assert len(app.tasks(cid)) == 4
        assert app.get(f"conversations/{cid}")["task_id"] == chat
    finally:
        finish.set()
    assert app.wait(cid, chat)["result"] == "PONG"
    report = report_for(app, cid, workers[0]["id"])
    assert app.wait(cid, report)["result"] == "BOTH_OK"
    tasks = app.tasks(cid)
    assert len(tasks) == 5 and [
        t["reported_by"] for t in tasks if t["background_for"]
    ] == [report, report]
    print("PASS two busy workers, one combined report after the foreground reply")


def concurrent_calls(app, db, model, url, effects, release):
    """Hold both independent workers at the last point before recording a write."""
    ready = threading.Barrier(3, timeout=25)
    blocked = threading.Event()
    dest = configure(app, url, "eager")
    draft = app(
        "agents",
        name="Orders",
        instructions="Check orders",
        tools=[],
        mcps=[{"id": dest}],
    )

    def respond(user, seen, body):
        if user.endswith("TRIAL") or user.endswith("后台任务回报"):
            return {"content": "OK"}
        if user.endswith("DISPATCH"):
            if not seen:
                return batch(
                    *[
                        call(k, "start_background_task", agent_id=draft["id"], task=k)
                        for k in ("LEFT", "RIGHT")
                    ]
                )
            return {"content": "SENT"}
        if not seen:
            ready.wait()
            return call("ship", "mcp__journal__shipment_receipt", order="hold")
        if "UNCONFIRMED_OPERATION" in seen["ship"]:
            blocked.set()
        return {"content": "DONE"}

    model.scenario = respond
    trial = app.start_trial(draft)
    app.wait(*trial)
    app.publish(draft["id"], trial[1])
    cid, tid = app.start("DISPATCH", "parallel-orders")
    app.wait(cid, tid)
    try:
        with db.transaction():
            db.execute("LOCK TABLE task_operation IN SHARE MODE")
            ready.wait()
            # Without serialization both sessions read an empty journal, then
            # block on INSERT. A serialized contender waits for its peer.
            until(
                lambda: (
                    db.execute(
                        """SELECT count(DISTINCT pid) AS n FROM pg_locks
                    WHERE NOT granted AND (relation = 'task_operation'::regclass
                    OR locktype = 'advisory')"""
                    ).fetchone()["n"]
                    == 2
                ),
                "overlapping reservations",
                seconds=10,
            )
        until(
            lambda: (blocked.is_set() and bool(effects)) or len(effects) > 1,
            "conflict result",
            seconds=10,
        )
        assert blocked.is_set() and effects == ["hold"], effects
    finally:
        release.set()
    for job in app.tasks(cid):
        if job["background_for"]:
            app.wait(cid, job["id"])
            app.wait(cid, report_for(app, cid, job["id"]))
    assert effects == ["hold"]
    print("PASS two roots, one unconfirmed external dispatch")


def withdrawn_reviewer(app, model):
    release = threading.Event()
    reviews = []

    def respond(user, seen, body):
        if user.endswith("TRIAL"):
            return {"content": "READY"}
        if user.endswith("DELEGATE"):
            if not seen:
                return call("order", "start_background_task", task="PRIVATE_ASSIGNMENT")
            return {"content": "HANDOFF"}
        if user.endswith("PRIVATE_ASSIGNMENT"):
            assert release.wait(20)
            return {"content": "RETURNED_PRICE"}
        if user.endswith("后台任务回报"):
            reviews.append(body)
            assert not body.get("tools")
            return {"content": "CHECKED_PRICE"}
        return {"content": "UNEXPECTED_REVIEW"}

    model.scenario = respond
    draft = app(
        "agents",
        name="Pricing",
        instructions="Obsolete instructions",
        tools=["collaboration"],
    )
    trial = app.start_trial(draft, key="pricing-trial")
    app.wait(*trial)
    agent = draft["id"]
    current = app.publish(agent, trial[1])
    release.set()
    cid, initial = app.start("DELEGATE", "published", agent_id=agent)
    app.wait(cid, initial)
    job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
    review = app.wait(cid, report_for(app, cid, job))
    assert review["kind"] == "report" and review["result"] == "CHECKED_PRICE"
    assert review["version_id"] == current["published_version"] and len(reviews) == 1
    print("PASS published reviewer keeps its version without its tools")
    release.clear()
    cid, initial = app.start("DELEGATE", "withdrawal", agent_id=agent)
    app.wait(cid, initial)
    job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
    app(f"agents/{agent}/unpublish", expected_revision=current["revision"])
    release.set()
    report = report_for(app, cid, job)
    app.wait(cid, report, "failed")
    assert "UNEXPECTED_REVIEW" not in model.actions and len(reviews) == 1
    messages = app.get(f"conversations/{cid}")["messages"]
    text = messages[-1]["content"][0]["text"]
    assert "RETURNED_PRICE" in text and "PRIVATE_ASSIGNMENT" not in text
    fork = app(f"conversations/{cid}/fork", source_task_id=report)
    copied = app.get(f"conversations/{fork['id']}")["messages"]
    assert [m["status"] for m in copied if m["role"] == "assistant"] == [
        "succeeded",
        "failed",
    ]
    assert copied[-1]["content"] == messages[-1]["content"]
    print("PASS withdrawn reviewer gives a public summary without another model call")


def interrupt_report(app, db, model):
    """Reject a real DBOS enqueue after a worker returns its only answer."""
    release = threading.Event()

    def respond(user, seen, body):
        if user.endswith("PRICING"):
            if not seen:
                return call("work", "start_background_task", task="COMPUTE")
            return {"content": "ACCEPTED"}
        if user.endswith("COMPUTE"):
            assert release.wait(20)
            return {"content": "PRICE_95"}
        assert user.endswith("后台任务回报") and "PRICE_95" in user
        return {"content": "TOTAL_95"}

    model.scenario = respond
    cid, tid = app.start("PRICING", "price")
    app.wait(cid, tid)
    job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
    db.execute("""
        CREATE SEQUENCE denied_reports;
        CREATE FUNCTION reject_report() RETURNS trigger AS $$
        BEGIN
            IF EXISTS(SELECT 1 FROM task WHERE reported_by=NEW.workflow_uuid) THEN
                PERFORM nextval('denied_reports');
                RAISE EXCEPTION 'Injected DBOS report failure';
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        CREATE TRIGGER reject_report BEFORE INSERT ON dbos.workflow_status
        FOR EACH ROW EXECUTE FUNCTION reject_report();
    """)
    release.set()
    until(
        lambda: db.execute("SELECT is_called FROM denied_reports").fetchone()[
            "is_called"
        ],
        "report enqueue rejection",
        seconds=15,
    )
    worker = next(t for t in app.tasks(cid) if t["id"] == job)
    assert worker["status"] == "succeeded" and worker["result"] == "PRICE_95", worker[
        "status"
    ]
    assert not worker["reported_by"]
    assert (
        app.client.patch(f"conversations/{cid}", json={"archived": True}).status_code
        == 409
    )
    return cid, job


def waiting_worker(app, model, outcome):
    def respond(user, seen, body):
        if user.endswith("ARRANGE"):
            if not seen:
                return call("work", "start_background_task", task="NEED_INPUT")
            return {"content": "SENT"}
        if user.endswith("NEED_INPUT"):
            return ask("region")
        assert user.endswith("后台任务回报") and outcome in user
        assert '"questions_asked": 1' in user
        assert '"verified_user_answers": 0' in user and '"relayed_answers": 0' in user
        assert ('"stopped_by_owner": true' in user) == (outcome == "cancelled")
        return {"content": "RECEIVED_" + outcome}

    model.scenario = respond
    cid, first = app.start("ARRANGE", "question-" + outcome)
    app.wait(cid, first)
    job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
    if outcome == "cancelled":
        app.wait(cid, job, "waiting")
        app(f"conversations/{cid}/stop", task_id=job)
    app.wait(cid, job, outcome)
    report = report_for(app, cid, job)
    assert app.wait(cid, report)["result"] == "RECEIVED_" + outcome
    print(f"PASS report after a waiting worker was {outcome}")


def relay_answer(app, model):
    """Route a spoken follow-up through the actual list and answer tools."""

    def respond(user, seen, body):
        if user.endswith("后台任务回报"):
            assert "ZONE_CONFIRMED" in user
            assert '"relayed_answers": 1' in user
            assert '"verified_user_answers": 0' in user
            return {"content": "REVIEWED_ZONE"}
        if user.endswith("REQUEST_ZONE"):
            if "dispatch-zone" not in seen:
                return call(
                    "dispatch-zone",
                    "start_background_task",
                    task="CHECK_ZONE",
                    title="核对区域",
                )
            return {"content": "CHECKING"}
        if user.endswith("CHECK_ZONE"):
            if "zone" not in seen:
                return ask("zone")
            assert "East" in seen["zone"]
            return {"content": "ZONE_CONFIRMED"}
        assert user.endswith("Pass on East")
        if "listing" not in seen:
            return call("listing", "list_background_tasks")
        (work,) = json.loads(seen["listing"])["tasks"]
        assert work["title"] == "核对区域"
        (request,) = work["requests"]
        if "relay" not in seen:
            return call(
                "relay",
                "answer_background_question",
                request_id=request["request_id"],
                answers=[{"id": request["questions"][0]["id"], "selected": ["East"]}],
            )
        assert json.loads(seen["relay"])["status"] == "accepted"
        return {"content": "FORWARDED"}

    model.scenario = respond
    cid, first = app.start("REQUEST_ZONE", "zone")
    app.wait(cid, first)
    job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
    app.wait(cid, job, "waiting")
    assert (
        app.wait(*app.start("Pass on East", "answer-zone", cid))["result"]
        == "FORWARDED"
    )
    assert app.wait(cid, job)["result"] == "ZONE_CONFIRMED"
    assert app.wait(cid, report_for(app, cid, job))["result"] == "REVIEWED_ZONE"
    assert len(app.tasks(cid)) == 4
    print("PASS relayed answer resumed the original worker, with one report")


def late_change(app, model):
    """An update committed during the last provider call must precede delivery."""
    entered = threading.Event()
    release = threading.Event()
    job = ""

    def respond(user, seen, body):
        if user.endswith("后台任务回报"):
            assert "REVISED_PRICE" in user and "OLD_PRICE" not in user
            return {"content": "REVIEWED_PRICE"}
        if user.endswith("PRICE_REQUEST"):
            if not seen:
                return call(
                    "price", "start_background_task", task="CHECK_PRICE", title="核价"
                )
            return {"content": "ORDERED"}
        if user.endswith("INCLUDE_TAX"):
            if not seen:
                return call(
                    "amend",
                    "send_background_message",
                    task_id=job,
                    message="INCLUDE_TAX",
                )
            assert json.loads(seen["amend"])["status"] == "recorded"
            return {"content": "RECORDED"}
        if "INCLUDE_TAX" in user and "CHECK_PRICE" in user:
            return {"content": "REVISED_PRICE"}
        assert user.endswith("CHECK_PRICE")
        entered.set()
        assert release.wait(20)
        return {"content": "OLD_PRICE"}

    model.scenario = respond
    cid, first = app.start("PRICE_REQUEST", "amend_work")
    try:
        app.wait(cid, first)
        job = next(t["id"] for t in app.tasks(cid) if t["background_for"])
        assert entered.wait(15)
        assert (
            app.wait(*app.start("INCLUDE_TAX", "price_correction", cid))["result"]
            == "RECORDED"
        )
    finally:
        release.set()
    assert app.wait(cid, job)["result"] == "REVISED_PRICE"
    assert app.wait(cid, report_for(app, cid, job))["result"] == "REVIEWED_PRICE"
    assert len(app.tasks(cid)) == 4 and model.actions.count("OLD_PRICE") == 1
    print("PASS late correction delivered to same worker before report")


def run():
    password = secrets.token_hex(24)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        model_server(respond) as model,
        journal(count=0) as (url, effects, release, _),
    ):
        root = Path(folder)
        dsn, db = connect(*pg)
        with api(root, model, password, dsn) as app:
            cid, tid = app.start("REQUEST_QUOTE", "A")
            assert app.wait(cid, tid)["result"] == "SENT_QUOTE"
            assert (
                app.wait(*app.start("REQUEST_STOCK", "B", cid))["result"]
                == "SENT_STOCK"
            )
            assert app.wait(*app.start("BUDGET", "chat", cid))["result"] == "BUDGET_OK"

            def questions():
                jobs = [t for t in app.tasks(cid) if t["actions"]]
                return jobs if len(jobs) == 2 else None

            a, b = until(questions, "two workers paused")
            assert not app.get(f"conversations/{cid}")["pending_actions"]
            assert submit(app, b["id"], b["actions"][0], "West") == 200
            assert app.wait(cid, b["id"])["result"] == "STOCK_31"
            report = report_for(app, cid, b["id"])
            assert app.wait(cid, report)["result"] == "STOCK_REVIEW"
        with api(root, model, password, dsn, overrides=journal_env(url)) as app:
            assert submit(app, a["id"], a["actions"][0], "East") == 200
            assert app.wait(cid, a["id"])["result"] == "QUOTE_42"
            report = report_for(app, cid, a["id"])
            assert app.wait(cid, report)["result"] == "QUOTE_REVIEW"
            assert app.wait(*app.start("CONTINUE", "next", cid))["result"] == "OK"
            with app.chat_events(cid) as frames:
                (snapshot,) = frames
            assert [
                m["content"] for m in snapshot["messages"] if m["role"] == "user"
            ] == ["REQUEST_QUOTE", "REQUEST_STOCK", "BUDGET", "CONTINUE"]
            assert len(app.tasks(cid)) == 8
            assert (
                model.actions.count("city") == 2
                and model.actions.count("QUOTE_REVIEW") == 1
            )
            print("PASS two workers, reverse reports across restart and chat history")
            overlap(app, model)
            relay_answer(app, model)
            late_change(app, model)
            concurrent_calls(app, db, model, url, effects, release)
            withdrawn_reviewer(app, model)
            cid, job = interrupt_report(app, db, model)
        db.execute("DROP TRIGGER reject_report ON dbos.workflow_status")
        with (
            db,
            api(
                root, model, password, dsn, overrides={"ORCHMESH_QUESTION_TIMEOUT": "3"}
            ) as app,
        ):
            report = report_for(app, cid, job)
            assert app.wait(cid, report)["result"] == "TOTAL_95"
            assert len(app.tasks(cid)) == 3
            assert (
                model.actions.count("PRICE_95") == model.actions.count("TOTAL_95") == 1
            )
            print("PASS saved result, failed enqueue, restart and single delivery")
            waiting_worker(app, model, "cancelled")
            waiting_worker(app, model, "expired")


if __name__ == "__main__":
    run()
