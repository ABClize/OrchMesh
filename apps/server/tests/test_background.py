"""Independent work in one conversation, through real tool and HTTP boundaries."""

from contextlib import aclosing

from conftest import authenticated
from test_task_coordination import series
from toolkit import invoke

from orchmesh.platform.background import report_ready
from orchmesh.platform.coordination import claim
from orchmesh.platform.lifecycle import finish
from orchmesh.platform.turn import prepare
from orchmesh.storage import Task


async def deliver(service, tid):
    async with service.db.sessions.begin() as session:
        await report_ready(session, service, tid)


async def dispatch(service, token, job, key="assign", **options):
    async with service.db.sessions.begin() as session:
        turn = await prepare(session, await session.get(Task, token.task_id), token)
    return await invoke(
        service,
        token,
        "start_background_task",
        {"task": job, **options},
        key,
        turn=turn,
    )


async def test_dispatch_replay_chat_and_upload_while_worker_is_running(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        url = f"/api/conversations/{root.conversation_id}"
        job = await dispatch(service, root, "核对报价")
        assert await dispatch(service, root, "核对报价") == job
        assert service.client.enqueue_in_transaction.call_count == 2
        async with service.db.sessions.begin() as session:
            token = await claim(session, job["task_id"])
            worker = await session.get(Task, token.task_id)
            assert worker.root_id == worker.id and worker.parent_id is None
            assert (
                worker.inputs.start_after_entry is None and worker.frozen_grants == {}
            )
            turn = await prepare(session, worker, token)
            assert not turn.builtin.background and not turn.builtin.memory
            assert turn.builtin.collaboration and not turn.builtin.agent_author
            assert (
                await finish(session, service, root, "succeeded", {"summary": "已安排"})
                is None
            )
        snapshot = (await client.get(url)).json()
        assert snapshot["task_id"] == root.task_id and snapshot["status"] == "succeeded"
        assert [m["content"] for m in snapshot["messages"]] == ["报价"]
        upload = await client.post(url + "/inputs", files={"file": ("库存.txt", b"ok")})
        assert upload.status_code in (200, 201), upload.text
        second = await client.post(
            url + "/runs", json={"text": "讨论预算", "request_id": "next"}
        )
        assert second.status_code == 202, second.text
        assert (
            await client.post(url + "/runs", json={"text": "冲突", "request_id": "dup"})
        ).status_code == 409
        assert (
            await client.post(url + "/stop", json={"task_id": second.json()["id"]})
        ).status_code == 200
        async with service.db.sessions.begin() as session:
            assert (await session.get(Task, token.task_id)).status == "running"


async def test_personal_skill_choices_do_not_disable_an_independent_worker(app):
    from test_capabilities import seed_skill
    from test_task_coordination import start

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        async with service.db.sessions.begin() as session:
            seed_skill(session, root.owner, "quote-helper", private=True)
            seed_skill(session, root.owner, "my-pricing")
            await finish(session, service, root, "succeeded", {"summary": "开始"})
        chat = await start(
            service,
            root.owner,
            root.conversation_id,
            "selected",
            prompt="/quote-helper /my-pricing 核价，另派人查库存",
        )
        job = (await dispatch(service, chat, "查库存"))["task_id"]
        async with service.db.sessions.begin() as session:
            actor = await prepare(session, await session.get(Task, chat.task_id), chat)
            assert "quote-helper" in actor.material and "my-pricing" in actor.material
            worker = await claim(session, job)
            turn = await prepare(session, await session.get(Task, job), worker)
            assert (
                "quote-helper" not in turn.material
                and "my-pricing" not in turn.material
            )
            await finish(
                session, service, worker, "succeeded", {"summary": "库存 30 件"}
            )


async def test_results_wait_for_chat_then_wake_one_reviewer_and_never_fake_a_user(app):
    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        url = f"/api/conversations/{root.conversation_id}"
        a, b = [
            (await dispatch(service, root, name, name))["task_id"]
            for name in ["查报价", "查库存"]
        ]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "已安排"})
        next_id = (
            await client.post(
                url + "/runs", json={"text": "预算多少", "request_id": "chat"}
            )
        ).json()["id"]
        async with service.db.sessions.begin() as session:
            current = await claim(session, next_id)
            await finish(
                session,
                service,
                await claim(session, b),
                "succeeded",
                {"summary": "还剩 30 件"},
            )
            await finish(
                session,
                service,
                await claim(session, a),
                "succeeded",
                {"summary": "含税单价 20 元"},
            )
        await deliver(service, a)
        await deliver(service, b)
        assert (await client.get(url)).json()["task_id"] == next_id
        assert service.client.enqueue_in_transaction.call_count == 4
        async with service.db.sessions.begin() as session:
            await finish(session, service, current, "succeeded", {"summary": "600"})
        await deliver(service, next_id)
        chat = (await client.get(url)).json()
        assert chat["status"] == "accepted" and chat["task_id"] != next_id
        calls = {c["id"]: c for c in (await client.get(url + "/graph")).json()["calls"]}
        assert calls[next_id]["kind"] == "chat" and calls[a]["kind"] == "background"
        reviewer = calls[chat["task_id"]]
        assert reviewer["kind"] == "report"
        assert reviewer["version_id"] == calls[next_id]["version_id"] == "assistant-v1"
        assert [m["content"] for m in chat["messages"] if m["role"] == "user"] == [
            "报价",
            "预算多少",
        ]
        async with service.db.sessions.begin() as session:
            review = await claim(session, chat["task_id"])
            report = await session.get(Task, review.task_id)
            assert (
                (await session.get(Task, a)).reported_by
                == (await session.get(Task, b)).reported_by
                == report.id
            )
            turn = await prepare(session, report, review)
            assert "含税单价 20 元" in turn.material and "还剩 30 件" in turn.material
            assert not turn.builtin.background and not turn.builtin.execution
            await finish(
                session,
                service,
                review,
                "succeeded",
                {"summary": "库存 30 件，共 600 元。"},
            )
        assert service.client.enqueue_in_transaction.call_count == 5
        final = (await client.get(url)).json()["messages"][-1]
        assert (
            final["id"] == chat["messages"][-1]["id"] and final["role"] == "assistant"
        )
        assert final["content"][-1]["text"] == "库存 30 件，共 600 元。"


async def test_activity_scopes_answers_and_stops_to_one_assignment(app):
    from test_task_coordination import answer_for, published, question

    from orchmesh.platform.coordination import delegate
    from orchmesh.platform.lifecycle import advance, confirm_stop
    from orchmesh.platform.pauses import pause

    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as other,
    ):
        service, root = await series(app, client, 0)
        agent = await published(service, root.owner)
        a = (await dispatch(service, root, "查报价", "a", agent_id=agent))["task_id"]
        b = (await dispatch(service, root, "查库存", "b"))["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "已安排"})
            token = await claim(session, a)
            assert (await session.get(Task, a)).agent_id == agent
            first = await pause(session, token, [question()])
            worker = await claim(session, b)
        child_id = (
            await delegate(service, worker, "sub", agent, "查分仓", delivery="report")
        )["task_id"]
        graph = (
            await client.get(f"/api/conversations/{root.conversation_id}/graph")
        ).json()
        assert next(c["kind"] for c in graph["calls"] if c["id"] == child_id) == "child"
        async with service.db.sessions.begin() as session:
            second = await pause(session, await claim(session, child_id), [question()])
        assert (await other.get("/api/activity")).json() == []
        jobs = {i["task_id"]: i for i in (await client.get("/api/activity")).json()}
        assert set(jobs) == {a, b}
        assert jobs[a]["pending_actions"][0]["task_id"] == a
        assert jobs[b]["pending_actions"][0]["task_id"] == child_id
        assert (
            await client.post(f"/api/tasks/{a}/answers", json=answer_for(second))
        ).status_code == 409
        assert (
            await client.post(f"/api/tasks/{a}/answers", json=answer_for(first))
        ).status_code == 200
        url = f"/api/conversations/{root.conversation_id}"
        assert (await other.post(url + "/stop", json={"task_id": b})).status_code == 404
        assert (
            await client.post(url + "/stop", json={"task_id": b})
        ).status_code == 200
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, a, first)
            assert resumed.results == {"ask": {"地区": ["华东"]}}
            assert (await session.get(Task, child_id)).status == "cancelling"
            await confirm_stop(session, service, child_id)
            await confirm_stop(session, service, b)
            assert (await session.get(Task, a)).status == "running"
            await finish(
                session, service, resumed.token, "succeeded", {"summary": "华东已报价"}
            )
        jobs = {i["task_id"]: i for i in (await client.get("/api/activity")).json()}
        assert jobs[b]["status"] == "cancelled" and jobs[a]["status"] == "succeeded"
        assert not any(i["pending_actions"] for i in jobs.values())


async def test_reviewer_sees_verified_answer_receipt_but_not_private_selections(app):
    import json

    from test_task_coordination import answer_for, question

    from orchmesh.platform.lifecycle import advance
    from orchmesh.platform.pauses import pause

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        url = f"/api/conversations/{root.conversation_id}"
        job = (await dispatch(service, root, "按所选地区计算"))["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "已派工"})
            pid = await pause(session, await claim(session, job), [question()])
        assert (
            await client.post(f"/api/tasks/{job}/answers", json=answer_for(pid))
        ).status_code == 200
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, job, pid)
            await finish(
                session, service, resumed.token, "succeeded", {"summary": "应收 95 元"}
            )
        await deliver(service, job)
        review_id = (await client.get(url)).json()["task_id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, review_id)
            turn = await prepare(session, await session.get(Task, review_id), token)
            assert "华东" not in turn.material
            assert json.loads(turn.material)["reports"][0]["verified_user_answers"] == 1
            await finish(
                session, service, token, "failed", {"error": "model unavailable"}
            )
        messages = (await client.get(url)).json()["messages"]
        assert "应收 95 元" in messages[-1]["content"][0]["text"]
        assert "按所选地区计算" not in messages[-1]["content"][0]["text"]
        assert messages[-1]["role"] == "assistant"
        branch = (await client.post(url + "/fork")).raise_for_status().json()["id"]
        copied = (await client.get(f"/api/conversations/{branch}")).json()["messages"]
        assert (
            copied[-1]["status"] == "failed"
            and copied[-1]["content"] == messages[-1]["content"]
        )


async def test_review_uses_current_prompt_policy_and_no_tools(app):
    from orchmesh.prompt_settings import Prompts, write_prompts

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        job = (await dispatch(service, root, "核价"))["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "已安排"})
            await finish(
                session,
                service,
                await claim(session, job),
                "succeeded",
                {"summary": "95"},
            )
        write_prompts(
            service.settings, Prompts(platform="当前平台规则", assistant="新助手指令")
        )
        await deliver(service, job)
        report_id = (
            await client.get(f"/api/conversations/{root.conversation_id}")
        ).json()["task_id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, report_id)
            review = await prepare(session, await session.get(Task, report_id), token)
            assert (
                "当前平台规则" in review.instructions
                and "新助手指令" in review.instructions
            )
            assert not review.builtin.execution and not review.builtin.background


async def test_report_cannot_hide_an_interrupted_authoring_receipt(app):
    import json

    from orchmesh.platform.builtin_skills import ensure_builtins

    async with aclosing(await authenticated(app)) as client:
        async with app.state.db.sessions.begin() as session:
            await ensure_builtins(session)
        service, root = await series(app, client, 0)
        url = f"/api/conversations/{root.conversation_id}"
        job = (await dispatch(service, root, "核价"))["task_id"]
        draft = await invoke(
            service,
            root,
            "save_agent_draft",
            {
                "name": "My assistant",
                "instructions": "private draft rules",
                "example": "example",
            },
            "save",
        )
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "failed", {"error": "timeout"})
            await finish(
                session,
                service,
                await claim(session, job),
                "succeeded",
                {"summary": "95 元"},
            )
        await deliver(service, job)
        report = (await client.get(url)).json()["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                await claim(session, report),
                "succeeded",
                {"summary": "95 元"},
            )
        next_id = (
            await client.post(
                url + "/runs", json={"request_id": "resume", "text": "继续改草稿"}
            )
        ).json()["id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, next_id)
            turn = await prepare(session, await session.get(Task, next_id), token)
            hint = json.loads(turn.material or "{}").get("interrupted_draft")
            assert hint and hint["draft_id"] == draft.return_value["draft_id"]
            assert "private draft rules" not in turn.material


async def test_assignment_files_are_explicit_and_report_fork_has_only_delivered_work(
    app,
):
    import uuid

    import pytest
    from fastapi import HTTPException
    from scenarios import configure, start
    from test_history_branches import upload

    from orchmesh.platform.artifacts import store
    from orchmesh.platform.operations import local_receipt
    from orchmesh.platform.sharing import delegable_files

    service = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        url = f"/api/conversations/{cid}"
        shared = await upload(client, cid, "quote.txt")
        private = await upload(client, cid, "private.txt")
        main = await service.admit(
            owner, cid, "核算", "main", delegable_file_ids=[shared]
        )
        root = await start(service, main)
        with pytest.raises(HTTPException) as denied:
            await dispatch(service, root, "核算", "bad", input_ids=[private])
        assert denied.value.status_code == 404
        a = (await dispatch(service, root, "核算", "good", input_ids=[shared]))[
            "task_id"
        ]
        b = (await dispatch(service, root, "独立统计", "peer"))["task_id"]
        async with service.db.sessions.begin() as session:
            worker = await session.get(Task, a)
            assert set(worker.frozen_grants) == {shared}
            assert not await delegable_files(session, worker, {shared})
            assert not (await session.get(Task, b)).frozen_grants
            await finish(session, service, root, "succeeded", {"summary": "已安排"})
        async with service.db.sessions.begin() as session:
            token = await claim(session, a)
            worker = await session.get(Task, a)
            item = await store(
                service.settings.data_dir, a, "show", 0, "report.txt", b"total"
            )
            session.add(
                local_receipt(
                    worker,
                    "show",
                    "present",
                    {},
                    {"kind": "orchmesh.files.v1", "files": [item]},
                )
            )
            await finish(
                session, service, token, "succeeded", {"summary": "已交付报表"}
            )
            assert not (await session.get(Task, b)).frozen_grants
        await deliver(service, a)
        report = (await client.get(url)).json()["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                await claim(session, b),
                "succeeded",
                {"summary": "无附件"},
            )
            await finish(
                session,
                service,
                await claim(session, report),
                "succeeded",
                {"summary": "完成核算"},
            )
        await deliver(service, report)
        second = (await client.get(url)).json()["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(
                session,
                service,
                await claim(session, second),
                "succeeded",
                {"summary": "完成统计"},
            )
        assert (
            await client.post(url + "/fork", json={"source_task_id": a})
        ).status_code == 404
        for tid, expected in [
            (main, {shared, private}),
            (second, {shared, private, item["id"]}),
        ]:
            branch = (
                await client.post(url + "/fork", json={"source_task_id": tid})
            ).json()["id"]
            listing = await client.get(
                f"/api/conversations/{branch}/inputs?delegable=true"
            )
            assert {f["id"] for f in listing.json()} == expected


async def test_delivery_enqueue_rollback_then_retry_cannot_wake_another_chat(app):
    import pytest
    from test_task_coordination import start

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        original = f"/api/conversations/{root.conversation_id}"
        job = (await dispatch(service, root, "核对原对话报价"))["task_id"]
        async with service.db.sessions.begin() as session:
            worker = await claim(session, job)
            await finish(session, service, root, "succeeded", {"summary": "已交办"})
        cid = (await client.post("/api/conversations")).json()["id"]
        other = await start(service, root.owner, cid, "second")
        async with service.db.sessions.begin() as session:
            context = await prepare(
                session, await session.get(Task, other.task_id), other
            )
            assert "核对原对话报价" not in context.material
        async with service.db.sessions.begin() as session:
            await finish(session, service, worker, "succeeded", {"summary": "100 元"})
        service.client.enqueue_in_transaction.side_effect = RuntimeError("rollback")
        with pytest.raises(RuntimeError, match="rollback"):
            await deliver(service, job)
        assert (await client.get(original)).json()["task_id"] == root.task_id
        assert (await client.post(original + "/fork")).status_code == 409
        service.client.enqueue_in_transaction.side_effect = None
        row = next(
            t for t in (await client.get(original + "/tasks")).json() if t["id"] == job
        )
        assert row["status"] == "succeeded" and row["result"] == "100 元"
        assert row["reported_by"] is None
        await deliver(service, job)
        await deliver(service, job)
        report = (await client.get(original)).json()
        assert report["status"] == "accepted"
        async with service.db.sessions.begin() as session:
            assert (await session.get(Task, job)).reported_by == report["task_id"]
        second = (await client.get(f"/api/conversations/{cid}")).json()
        assert second["task_id"] == other.task_id and len(second["messages"]) == 1


async def test_chat_forwards_a_scoped_answer_and_resumes_only_the_original_question(
    app,
):
    import json

    import pytest
    from test_task_coordination import question, start

    from orchmesh.platform.lifecycle import advance
    from orchmesh.platform.pauses import pause
    from orchmesh.platform.tool_errors import PlatformToolError

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        a = (await dispatch(service, root, "核对库存", title="盘库存"))["task_id"]
        b = (await dispatch(service, root, "复核", "b"))["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "好的"})
            pid = await pause(session, await claim(session, a), [question()])
            await pause(session, await claim(session, b), [question()])
        chat = await start(
            service,
            root.owner,
            root.conversation_id,
            "forward",
            prompt="告诉库存助手查华东",
        )
        async with service.db.sessions.begin() as session:
            turn = await prepare(session, await session.get(Task, chat.task_id), chat)

        async def call(key, args, current=turn):
            return await invoke(
                service,
                current.token,
                "answer_background_question",
                args,
                key,
                turn=current,
            )

        jobs = await invoke(service, chat, "list_background_tasks", {}, turn=turn)
        job = next(r for r in jobs["tasks"] if r["task_id"] == a)
        (pending,) = job["requests"]
        assert pending["questions"][0]["question"] == "哪个地区？"
        args = {
            "request_id": pending["request_id"],
            "answers": [{"id": "地区", "selected": ["华东"]}],
        }
        unrelated = await start(
            service,
            root.owner,
            (await client.post("/api/conversations")).json()["id"],
            "other",
            prompt="查华东",
        )
        async with service.db.sessions.begin() as session:
            other = await prepare(
                session, await session.get(Task, unrelated.task_id), unrelated
            )
        with pytest.raises(PlatformToolError):
            await call("wrong", args, other)
        with pytest.raises(PlatformToolError):
            await call(
                "guess", {**args, "answers": [{"id": "地区", "selected": ["华南"]}]}
            )
        receipt = await call("send", args)
        assert receipt["status"] == "accepted" and receipt["task_id"] == a
        assert receipt["title"] == "盘库存"
        assert await call("send", args) == receipt
        with pytest.raises(PlatformToolError):
            await call("stale", args)
        assert [
            i["task_id"]
            for i in (await client.get("/api/activity")).json()
            if i["pending_actions"]
        ] == [b]
        async with service.db.sessions.begin() as session:
            resumed = await advance(session, service, a, pid)
            assert resumed.results == {"ask": {"地区": ["华东"]}}
            await finish(
                session, service, resumed.token, "succeeded", {"summary": "有货"}
            )
            await finish(session, service, chat, "succeeded", {"summary": "已提交"})
        await deliver(service, a)
        report = (
            await client.get(f"/api/conversations/{root.conversation_id}")
        ).json()["task_id"]
        async with service.db.sessions.begin() as session:
            token = await claim(session, report)
            review = await prepare(session, await session.get(Task, report), token)
        fact = json.loads(review.material)["reports"][0]
        assert fact["relayed_answers"] == 1 and fact["verified_user_answers"] == 0
        assert fact["questions_asked"] == 1 and "华东" not in review.material


async def test_stopped_work_keeps_question_fact_and_unread_until_owner_reads(app):
    import json

    from test_task_coordination import question

    from orchmesh.platform.lifecycle import confirm_stop
    from orchmesh.platform.pauses import pause

    async with (
        aclosing(await authenticated(app)) as client,
        aclosing(await authenticated(app, "two@example.com")) as stranger,
    ):
        service, root = await series(app, client, 0)
        job = (await dispatch(service, root, "核对早班到岗时间", title="早班排班"))[
            "task_id"
        ]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "sent"})
            await pause(session, await claim(session, job), [question()])
        url = f"/api/conversations/{root.conversation_id}"
        (await client.post(url + "/stop", json={"task_id": job})).raise_for_status()
        async with service.db.sessions.begin() as session:
            await confirm_stop(session, service, job)
        await deliver(service, job)
        report_id = (await client.get(url)).json()["task_id"]
        mark = f"/api/tasks/{report_id}/report-read"
        assert (await client.post(mark)).status_code == 404
        async with service.db.sessions.begin() as session:
            claim_token = await claim(session, report_id)
            turn = await prepare(
                session, await session.get(Task, report_id), claim_token
            )
            fact = json.loads(turn.material)["reports"][0]
            assert fact["stopped_by_owner"] and fact["questions_asked"] == 1
            assert fact["verified_user_answers"] == fact["relayed_answers"] == 0
            await finish(
                session, service, claim_token, "succeeded", {"summary": "已停止排班"}
            )
        assert (await stranger.post(mark)).status_code == 404
        assert (await client.post(f"/api/tasks/{job}/report-read")).status_code == 404
        (item,) = (await client.get("/api/activity")).json()
        assert (
            item["work_title"] == "早班排班" and item["unread_report_id"] == report_id
        )
        for _ in range(2):
            (await client.post(mark)).raise_for_status()
        assert (await client.get("/api/activity")).json()[0]["unread_report_id"] is None


async def test_followup_preserves_numbers_and_leaves_question_open(
    app,
):
    import pytest
    from test_task_coordination import question, start

    from orchmesh.platform.pauses import pause
    from orchmesh.platform.tool_errors import PlatformToolError

    async with aclosing(await authenticated(app)) as client:
        service, root = await series(app, client, 0)
        tid = (await dispatch(service, root, "核对每箱数量"))["task_id"]
        async with service.db.sessions.begin() as session:
            await finish(session, service, root, "succeeded", {"summary": "好的"})
            pid = await pause(session, await claim(session, tid), [question()])
        chat = await start(
            service,
            root.owner,
            root.conversation_id,
            "update",
            prompt="查华东，每箱19杯，含运费，单价2.5元。",
        )
        async with service.db.sessions.begin() as session:
            turn = await prepare(session, await session.get(Task, chat.task_id), chat)

        async def send(text, key="note", target=tid):
            return await invoke(
                service,
                chat,
                "send_background_message",
                {"task_id": target, "message": text},
                key,
                turn=turn,
            )

        with pytest.raises(PlatformToolError):
            await send("含运费", "chat", chat.task_id)
        with pytest.raises(PlatformToolError):
            await send("免运费", "guess")
        with pytest.raises(PlatformToolError):
            await send("9杯", "truncated")
        with pytest.raises(PlatformToolError):
            await send("5元", "decimal")
        receipt = await send("每箱19杯，含运费")
        assert receipt["status"] == "recorded" and receipt["awaiting_input"]
        assert await send("每箱19杯，含运费") == receipt
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            assert task.pause_id == pid and task.status == "waiting"
            assert task.supplements == [
                {"source": chat.task_id, "text": "每箱19杯，含运费", "included": False}
            ]
        jobs = await invoke(service, chat, "list_background_tasks", {}, turn=turn)
        (request,) = jobs["tasks"][0]["requests"]
        with pytest.raises(PlatformToolError):
            await invoke(
                service,
                chat,
                "answer_background_question",
                {
                    "request_id": request["request_id"],
                    "answers": [{"id": "地区", "custom": "9杯"}],
                },
                "cut",
                turn=turn,
            )
        (
            await client.post(
                f"/api/conversations/{root.conversation_id}/stop", json={"task_id": tid}
            )
        ).raise_for_status()
        with pytest.raises(PlatformToolError):
            await send("含运费", "stopped")
