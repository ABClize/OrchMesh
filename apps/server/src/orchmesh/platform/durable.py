"""The only execution path. DBOS owns replay, scheduling, notification and waiting."""

import asyncio
from dataclasses import dataclass, replace
from typing import Any

from dbos import DBOS, AsyncSQLAlchemyDatasource, DBOSClient
from pydantic_ai import Conversation, DeferredToolRequests
from pydantic_ai.exceptions import RunTimedOut, UsageLimitExceeded
from pydantic_ai.messages import ModelRequest

from ..logging import failure
from ..models import http_client
from . import agent, history, lifecycle, remote_tools, transcript
from .context import InputTooLarge, fit_history
from .coordination import Claim, NoLongerActive, authorized, claim, locked_task
from .dispatch import QUEUE, VERSION
from .pauses import pause
from .runtime import bind, current
from .tasks import Tasks

ds: AsyncSQLAlchemyDatasource
runtime: Any
begin: Any
publish: Any
resume: Any
retire: Any
mark_failure: Any


async def begin_task(tid: str) -> Claim:
    session = ds.sql_session()
    token = await claim(session, tid)
    await session.flush()
    await history.open_branch(session, await locked_task(session, tid))
    return token


@DBOS.step()
async def read_turn(token: Claim, resuming: bool):
    async with current().db.sessions.begin() as session:
        task = await authorized(session, token)
        turn = await agent.prepare(session, task, token)
        conversation = await history.load(session, task, resuming=resuming)
        size = 0
        if task.inputs.start_after_entry:
            # The branch contains exactly the inherited prefix at first admission.
            size = len(conversation.messages)
            if resuming:
                size -= len(await transcript.entries(session, task))
                if size < 0:
                    raise ValueError("Invalid history prefix")
        connections = await remote_tools.profiles(session, current().settings, task)
    # Bound the replay snapshot before DBOS persists it. InspectRequest will
    # further narrow this window using the actual tools for each model request.
    omitted = 0
    if size:
        candidate = list(conversation.messages)
        if not resuming:
            candidate.append(
                ModelRequest.user_text_prompt(
                    turn.prompt, instructions=turn.instructions
                )
            )
        omitted = fit_history(turn.model, candidate, [], size)
        conversation = history.window(conversation, omitted)
    catalog, failed = await remote_tools.discover(connections, current().settings)
    if failed:
        turn = replace(
            turn,
            instructions=turn.instructions
            + "\n当前无法读取以下 MCP 连接的工具，不能声称已执行。"
            + "、".join(failed),
        )
    turn = replace(
        turn,
        offset=size - omitted,
        history_base=omitted,
        catalog=turn.catalog + catalog,
    )
    return turn, history.pack(conversation)


async def publish_turn(token: Claim, conversation, output, state: dict) -> str | None:
    session = ds.sql_session()
    task = await locked_task(session, token.task_id)
    token.verify(task)
    cursor = await history.save(session, task, conversation)
    if isinstance(output, DeferredToolRequests):
        return await pause(
            session,
            token,
            agent.actions(output),
            question_timeout=current().settings.question_timeout,
            state={**state, **cursor},
        )
    return await lifecycle.finish(
        session, current(), token, "succeeded", {"summary": output, **state, **cursor}
    )


async def read_pause(tid: str, pid: str):
    return await lifecycle.advance(ds.sql_session(), current(), tid, pid)


async def record_failure(
    tid: str, message: str, token: Claim | None = None, pid: str | None = None
):
    return await lifecycle.fail_boundary(
        ds.sql_session(), current(), tid, message, token, pid
    )


async def finalize_stop(tid: str):
    await lifecycle.confirm_stop(ds.sql_session(), current(), tid)


@DBOS.step()
async def seal_once(tid: str, token: Claim | None, save: bool) -> dict | None:
    try:
        return await current().sandboxes.release(tid, token, save=save)
    except NoLongerActive:
        raise
    except Exception as exc:
        failure("workspace.stop", exc, task_id=tid)
        return None


async def seal(tid: str, token: Claim | None, *, save: bool = False) -> dict:
    backoff = 1
    while True:
        state = await seal_once(tid, token, save)
        if state is not None:
            return state
        await DBOS.sleep_async(backoff)
        backoff = min(60, backoff * 2)


@dataclass(frozen=True)
class RunResult:
    conversation: Conversation | None = None
    output: str | DeferredToolRequests | None = None
    error: str | None = None


@DBOS.workflow()
async def run_agent_turn(token: Claim, answers: dict | None) -> RunResult:
    """Isolate a timed model run from replay of the long-lived parent.

    Pydantic AI recovers the original run deadline. Once a turn has finished,
    DBOS must return that result rather than re-enter an expired run to replay
    earlier steps on the way to a user answer.
    """
    app = current()
    tid = token.task_id
    async with app.model_slots:
        app.active_runs.add(tid)
        try:
            turn, packed = await read_turn(token, answers is not None)
            result = await agent.run(runtime, turn, history.unpack(packed), answers)
            return RunResult(
                history.window(result.conversation, turn.offset), result.output
            )
        except NoLongerActive:
            return RunResult()
        except InputTooLarge:
            return RunResult(
                error="本任务内容超过模型上下文窗口，请减少输入、工具或单次读取内容，或选择更大窗口的模型。"
            )
        except UsageLimitExceeded:
            return RunResult(
                error="本任务已达到模型调用次数上限，请缩小任务范围后重试。"
            )
        except Exception as exc:
            failure("agent.turn", exc, task_id=tid)
            return RunResult(
                error="智能体本轮执行超时。"
                if isinstance(exc, RunTimedOut)
                else "智能体执行失败，请检查模型和工具状态。"
            )
        finally:
            app.active_runs.discard(tid)


async def one_turn(token: Claim, answers: dict | None, state: dict) -> str | None:
    # A preview lives through disk sealing and SQL commit. It must never
    # determine whether an agent or a tool is still executing.
    app = current()
    app.live[token.task_id] = []
    try:
        return await run_and_publish(token, answers, state)
    finally:
        app.live.pop(token.task_id, None)


async def run_and_publish(
    token: Claim, answers: dict | None, state: dict
) -> str | None:
    tid = token.task_id
    try:
        result = await run_agent_turn(token, answers)
    except Exception as exc:
        failure("task.run", exc, task_id=tid)
        result = RunResult(error="执行中断，未能取得本轮结果。")
    if result.error:
        await seal(tid, token)
        return await mark_failure(tid, result.error, token)
    if result.conversation is None or result.output is None:
        raise NoLongerActive

    # Replay can return a completed child with no stream events. Rebuild only
    # this task's suffix. Uncommitted present receipts stay pending.
    try:
        current().live[tid] = transcript.project(result.conversation.messages)
    except Exception as exc:
        failure("task.preview", exc, task_id=tid)

    # Limit capacity for model runs. A provider that is slow to confirm
    # VM exit must not monopolize a slot needed by unrelated agents.
    state = {**state, **(await seal(tid, token, save=True))}
    if state.get("workspace_error"):
        return await mark_failure(
            tid, "无法保存工作区。请检查容量或沙盒状态，原有快照未覆盖。", token
        )
    try:
        return await publish(token, result.conversation, result.output, state)
    except NoLongerActive:
        raise
    except Exception as exc:
        failure("task.publish", exc, task_id=tid)
        return await mark_failure(tid, "结果保存失败，未发布本轮输出。", token)


@DBOS.workflow()
async def execute_task(tid: str):
    try:
        try:
            token = await begin(tid)
        except NoLongerActive:
            raise
        except Exception as exc:
            failure("task.start", exc, task_id=tid)
            await mark_failure(tid, "任务启动失败，请核对历史会话是否完整。")
            return
        pid = await one_turn(token, None, {})
        while pid:
            try:
                decision = await resume(tid, pid)
            except NoLongerActive:
                raise
            except Exception as exc:
                failure("task.continue", exc, task_id=tid)
                pid = await mark_failure(tid, "无法恢复这轮等待，任务已中止。", pid=pid)
                continue
            if decision is None:
                break
            if decision.token:
                pid = await one_turn(
                    decision.token, decision.results, decision.state or {}
                )
            elif (decision.state or {}).get("join"):
                pid = decision.state["join"]
            else:
                # The authoritative answers are read in read_pause. No DB connection,
                # agent slot, or VM is required while awaiting a user or another task.
                await DBOS.recv_async(
                    topic=f"pause/{pid}", timeout_seconds=decision.timeout or 86400
                )
    except NoLongerActive:
        return


@DBOS.step()
async def cancel_workers(tids: list[str]):
    await DBOS.cancel_workflows_async(tids, cancel_children=True)


@DBOS.step()
async def drained(tid: str) -> bool:
    return tid not in current().active_runs


@DBOS.workflow()
async def close_tasks(tids: list[str]):
    await cancel_workers(tids)
    for tid in tids:
        while not await drained(tid):
            await DBOS.sleep_async(1)
        await seal(tid, None)
        await retire(tid)


async def start(service: Tasks) -> None:
    global ds, runtime, begin, publish, resume, retire, mark_failure
    bind(service)
    url = service.settings.database_url
    service.http = http_client(service.settings)
    await history.initialize(service.db)
    ds = await AsyncSQLAlchemyDatasource.create(url, engine=service.db.engine)
    transaction = ds.transaction(isolation_level="READ COMMITTED")
    begin = transaction(begin_task)
    publish = transaction(publish_turn)
    resume = transaction(read_pause)
    retire = transaction(finalize_stop)
    mark_failure = transaction(record_failure)
    DBOS(
        config={
            "name": "orchmesh",
            "system_database_url": url,
            "application_version": VERSION,
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    runtime = agent.build()
    DBOS.launch()
    service.client = DBOSClient(system_database_url=url, application_name="orchmesh")
    await DBOS.register_queue_async(QUEUE, polling_interval_sec=0.2)


async def close(service: Tasks) -> None:
    try:
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        await service.sandboxes.boxes.shutdown()
        if service.client:
            service.client.destroy()
            service.client = None
        if service.http:
            await service.http.aclose()
    finally:
        bind(None)
