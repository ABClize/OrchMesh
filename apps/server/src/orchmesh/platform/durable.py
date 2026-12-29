"""DBOS owns scheduling, durable waits and replay. Callbacks bind once per launch."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from dbos import DBOS, AsyncSQLAlchemyDatasource, SetWorkflowID
from pydantic_ai import Conversation
from pydantic_ai.exceptions import RunTimedOut, UsageLimitExceeded

from ..logging import failure
from . import agent, background, history, lifecycle, transcript, workflow_runtime
from .context import InputTooLarge
from .coordination import Claim, NoLongerActive, claim, locked_task
from .delivery import DeliveryFailure, InvalidDelivery, Selection
from .dispatch import close_workflow_id
from .result_schema import ResultMismatch
from .tasks import Tasks
from .tool_errors import PlatformToolError
from .turn import Turn, prepare_input


@dataclass(frozen=True)
class CompletedTurn:
    conversation: bytes
    summary: str | Selection | None


@dataclass(frozen=True)
class FailedTurn:
    message: str


def _register_turn(app: Tasks, attach: Callable[[], None]):
    runtime = agent.build()

    @DBOS.step(name="read_turn")
    async def read_turn(token: Claim, resuming: bool) -> tuple[Turn, bytes]:
        return await prepare_input(app, token, resuming)

    @DBOS.workflow(name="run_agent_turn")
    async def run_agent_turn(
        token: Claim, answers: dict | None
    ) -> CompletedTurn | FailedTurn | None:
        # A completed child replays its result without re-entering a Pydantic
        # run whose deadline may have expired during the parent's human wait.
        attach()
        async with app.model_run(token.task_id):
            try:
                turn, packed = await read_turn(token, answers is not None)
                result = await agent.run(
                    runtime, app, turn, history.unpack(packed), answers
                )
                if isinstance(result.output, DeliveryFailure):
                    return FailedTurn(result.output.message)
                conversation = history.window(result.conversation, turn.offset)
                return CompletedTurn(
                    history.pack(conversation),
                    result.output
                    if isinstance(result.output, (str, Selection))
                    else None,
                )
            except NoLongerActive:
                return None
            except PlatformToolError as exc:
                return FailedTurn(exc.public_message)
            except InputTooLarge:
                return FailedTurn(
                    "本任务内容超过模型上下文窗口，请减少输入、工具或单次读取内容，或选择更大窗口的模型。"
                )
            except UsageLimitExceeded:
                return FailedTurn(
                    "本任务已达到模型调用次数上限，请缩小任务范围后重试。"
                )
            except Exception as exc:
                failure("agent.turn", exc, task_id=token.task_id)
                return FailedTurn(
                    "智能体本轮执行超时。"
                    if isinstance(exc, RunTimedOut)
                    else "智能体执行失败，请检查模型和工具状态。"
                )

    async def run(
        token: Claim, answers: dict | None
    ) -> tuple[Conversation, str | Selection | None] | FailedTurn:
        try:
            result = await run_agent_turn(token, answers)
            if result is None:
                raise NoLongerActive
            if isinstance(result, FailedTurn):
                return result
            return history.unpack(result.conversation), result.summary
        except NoLongerActive:
            raise
        except Exception as exc:
            failure("task.run", exc, task_id=token.task_id)
            return FailedTurn("执行中断，未能取得本轮结果。")

    return run


def _register_seal(app: Tasks):
    @DBOS.step(name="seal_once")
    async def seal_once(tid: str, token: Claim | None, save: bool) -> dict | None:
        # A local exit signal is meaningful only inside this step. A new
        # process must still verify the guest's actual exit before settlement.
        if token is None:
            await app.wait_for_exit(tid)
        try:
            return await app.sandboxes.release(tid, token, save=save)
        except NoLongerActive:
            raise
        except Exception as exc:
            failure("workspace.stop", exc, task_id=tid)
            return None

    async def seal(tid: str, token: Claim | None, *, save: bool = False) -> dict:
        backoff = 1
        while True:
            workspace = await seal_once(tid, token, save)
            if workspace is not None:
                return workspace
            await DBOS.sleep_async(backoff)
            backoff = min(60, backoff * 2)

    return seal


def _register_tasks(
    app: Tasks, ds: AsyncSQLAlchemyDatasource, attach: Callable[[], None]
) -> None:
    run = _register_turn(app, attach)
    seal = _register_seal(app)
    transaction = ds.transaction(isolation_level="READ COMMITTED")

    @transaction
    async def begin(tid: str) -> tuple[Claim, bool] | None:
        session = ds.sql_session()
        token = await claim(session, tid)
        await session.flush()
        task = await locked_task(session, tid)
        workflow = task.workflow_version_id is not None
        if not workflow:
            await history.open_branch(session, task)
        if task.is_report and task.inputs.request_body.get("workflow_only"):
            conversation = await history.load(session, task, resuming=False)
            conversation.new_message_index = len(conversation.messages)
            await lifecycle.publish_turn(session, app, token, conversation, "", {})
            return None
        return token, workflow

    @transaction
    async def advance_workflow(
        token: Claim,
        answers: dict | None,
        completed: workflow_runtime.ToolResult | None,
    ):
        return await workflow_runtime.advance(
            ds.sql_session(), app, token, answers=answers, completed=completed
        )

    @DBOS.step(name="invoke_workflow_tool")
    async def invoke_workflow_tool(
        token: Claim, request: workflow_runtime.ToolRequest
    ) -> workflow_runtime.ToolResult:
        async with app.tool_run(token.task_id):
            return await workflow_runtime.invoke_tool(app, token, request)

    @transaction
    async def publish(
        token: Claim,
        conversation: Conversation,
        summary: str | Selection | None,
        workspace: dict,
    ) -> str | Claim | None:
        return await lifecycle.publish_turn(
            ds.sql_session(), app, token, conversation, summary, workspace
        )

    @transaction
    async def resume(tid: str, pid: str):
        return await lifecycle.advance(ds.sql_session(), app, tid, pid)

    @transaction
    async def mark_failure(
        tid: str, message: str, token: Claim | None = None, pid: str | None = None
    ) -> str | None:
        return await lifecycle.fail_boundary(
            ds.sql_session(), app, tid, message, token, pid
        )

    @transaction
    async def retire(tid: str) -> None:
        await lifecycle.confirm_stop(ds.sql_session(), app, tid)

    @transaction
    async def deliver(tid: str) -> None:
        await background.report_ready(ds.sql_session(), app, tid)

    async def deliver_reports(tid: str) -> None:
        # The outcome and its pending marker have already committed. Replay
        # only this transaction, including when recovering during the backoff.
        backoff = 1
        while True:
            try:
                await deliver(tid)
                return
            except Exception as exc:
                failure("task.report", exc, task_id=tid)
            await DBOS.sleep_async(backoff)
            backoff = min(60, backoff * 2)

    async def one_turn(
        token: Claim, workflow: bool, answers: dict | None = None
    ) -> str | Claim | None:
        tid = token.task_id
        if workflow:
            try:
                decision = await advance_workflow(token, answers, None)
                while isinstance(decision, workflow_runtime.ToolRequest):
                    completed = await invoke_workflow_tool(token, decision)
                    decision = await advance_workflow(token, None, completed)
                return decision
            except NoLongerActive:
                raise
            except PlatformToolError as exc:
                return await mark_failure(tid, exc.public_message, token)
            except Exception as exc:
                failure("workflow.advance", exc, task_id=tid)
                return await mark_failure(
                    tid, "流程执行中断，未能交付完整结果。", token
                )
        with app.preview(tid):
            result = await run(token, answers)
            if isinstance(result, FailedTurn):
                await seal(tid, token)
                return await mark_failure(tid, result.message, token)

            conversation, summary = result
            # Replayed children produce no stream. Rebuild the task suffix
            # while sealing, without granting access to unpublished files.
            try:
                app.live[tid] = transcript.public_steps(conversation.messages)
            except Exception as exc:
                failure("task.preview", exc, task_id=tid)

            workspace = await seal(tid, token, save=True)
            if workspace.get("workspace_error"):
                return await mark_failure(
                    tid, "无法保存工作区。请检查容量或沙盒状态，原有快照未覆盖。", token
                )
            try:
                return await publish(token, conversation, summary, workspace)
            except NoLongerActive:
                raise
            except PlatformToolError as exc:
                return await mark_failure(tid, exc.public_message, token)
            except ResultMismatch as exc:
                return await mark_failure(tid, str(exc), token)
            except InvalidDelivery:
                return await mark_failure(
                    tid, "交付物不符合委派要求，未发布结果。", token
                )
            except Exception as exc:
                failure("task.publish", exc, task_id=tid)
                return await mark_failure(tid, "结果保存失败，未发布本轮输出。", token)

    @DBOS.workflow(name="execute_task")
    async def execute_task(tid: str) -> None:
        attach()
        try:
            try:
                start = await begin(tid)
            except NoLongerActive:
                return
            except Exception as exc:
                failure("task.start", exc, task_id=tid)
                await mark_failure(tid, "任务启动失败，请核对历史会话是否完整。")
                await deliver_reports(tid)
                return
            if start is None:
                await deliver_reports(tid)
                return
            token, workflow = start
            pid = await one_turn(token, workflow)
            while pid:
                if isinstance(pid, Claim):
                    token = pid
                    pid = await one_turn(token, workflow)
                    continue
                try:
                    decision = await resume(tid, pid)
                except NoLongerActive:
                    return
                except PlatformToolError as exc:
                    pid = await mark_failure(tid, exc.public_message, pid=pid)
                    continue
                except ResultMismatch as exc:
                    pid = await mark_failure(tid, str(exc), pid=pid)
                    continue
                except InvalidDelivery:
                    pid = await mark_failure(
                        tid, "交付物不符合委派要求，未发布结果。", pid=pid
                    )
                    continue
                except Exception as exc:
                    failure("task.continue", exc, task_id=tid)
                    pid = await mark_failure(
                        tid, "无法恢复这轮等待，任务已中止。", pid=pid
                    )
                    continue
                match decision:
                    case None:
                        # A deadline or the last child settled this task in
                        # resume(). Its committed outcome still needs delivery.
                        break
                    case lifecycle.Resume(token, results):
                        pid = await one_turn(token, workflow, results)
                    case lifecycle.Join(pause_id):
                        pid = pause_id
                    case lifecycle.Wait(timeout):
                        # Wakeups only prompt another transactional read.
                        await DBOS.recv_async(
                            topic=f"pause/{pid}", timeout_seconds=timeout or 86400
                        )
        except NoLongerActive:
            return
        if token.task_id == token.root_id:
            await deliver_reports(tid)

    @DBOS.workflow(name="close_tasks")
    async def close_tasks(
        tid: str,
        children: lifecycle.StopBranches,
        cancel: list[str] | None = None,
        *,
        initiator: str | None = None,
    ) -> None:
        attach()
        if cancel:
            # The cleanup tree is independent of the cancelled execution trees.
            await DBOS.cancel_workflows_async(cancel, cancel_children=True)
        # Start siblings before waiting for any local tool or guest to exit.
        # Scope child IDs to this stop, even when two stops cover the same task.
        initiator = initiator or tid
        handles = []
        for child in sorted(children):
            with SetWorkflowID(close_workflow_id(initiator, child)):
                handles.append(
                    await DBOS.start_workflow_async(
                        close_tasks, child, children[child], initiator=initiator
                    )
                )
        await seal(tid, None)
        for handle in handles:
            await handle.get_result()
        await retire(tid)
        if tid == initiator:
            await deliver_reports(tid)


@asynccontextmanager
async def workflows(app: Tasks, ds: AsyncSQLAlchemyDatasource) -> AsyncIterator[None]:
    """Detach local coroutines at shutdown without cancelling durable work."""
    running: set[asyncio.Task] = set()
    closing = False

    def attach() -> None:
        if closing:
            raise asyncio.CancelledError
        task = asyncio.current_task()
        if task is None:
            raise RuntimeError("Expected an asyncio workflow")
        if task not in running:
            running.add(task)
            task.add_done_callback(running.discard)

    _register_tasks(app, ds, attach)
    try:
        yield
    finally:
        # DBOS borrows the FastAPI loop. Destroy only stops its own loop.
        closing = True
        for task in running:
            task.cancel()
        await asyncio.gather(*running, return_exceptions=True)
