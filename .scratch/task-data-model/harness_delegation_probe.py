"""Probe TaskControl with FunctionModel, locally and under DBOS on disposable SQLite.

From the repository root:
    apps/server/.venv/bin/python .scratch/task-data-model/harness_delegation_probe.py

Two calls with the same arguments are compared to DBOS replay of recorded calls.
The fork replays a prefix in the same process. It does not simulate a crash.
"""

import asyncio
import os
import re
import tempfile
import warnings
from collections.abc import AsyncIterator
from importlib.metadata import version
from pathlib import Path

from dbos import DBOS, SetWorkflowID
from pydantic_ai import Agent, RunContext
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai_harness.sub_agents import SubAgent, SubAgents, TaskControl


def replies(messages: list[ModelMessage]) -> list[str]:
    return [
        str(part.content)
        for message in messages
        for part in message.parts
        if isinstance(part, ToolReturnPart | RetryPromptPart)
    ]


def task_id(reply: str) -> str:
    match = re.search(r"Task ([0-9a-f]{32})\b", reply)
    assert match, reply
    return match[1]


def parent(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """The model always tries to cancel as soon as it receives an ID."""
    seen = replies(messages)
    args = {"agent_name": "worker", "task": "price", "background": True}
    if isinstance(messages[-1].parts[0], UserPromptPart) and seen:
        return ModelResponse(
            parts=[ToolCallPart("list_tasks", {}, tool_call_id="inspect")]
        )
    if not seen:
        assert {tool.name for tool in info.function_tools} == {
            "delegate_task",
            "cancel_task",
            "check_task",
            "list_tasks",
            "message_task",
            "answer_task",
        }
        return ModelResponse(
            parts=[ToolCallPart("delegate_task", args, tool_call_id="first")]
        )
    target = {"task_id": task_id(seen[0])}
    calls = {
        1: ("cancel_task", {**target, "force": True}),
        2: ("check_task", target),
        3: ("delegate_task", args),
        4: ("list_tasks", {}),
        5: ("delegate_task", {**args, "resume": target["task_id"]}),
        6: ("message_task", {**target, "message": "update"}),
        8: ("check_task", target),
    }
    if call := calls.get(len(seen)):
        return ModelResponse(
            parts=[ToolCallPart(*call, tool_call_id=f"call-{len(seen)}")]
        )
    return ModelResponse(parts=[TextPart("done")])


async def local_control() -> None:
    """Hold the worker open until the parent gets the receipt and cancels it."""
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def worker(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        try:
            yield "pending"
            started.set()
            await asyncio.Future()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        raise AssertionError("worker unexpectedly returned")

    async def lead(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen = replies(messages)
        if len(seen) == 1:
            await asyncio.wait_for(started.wait(), timeout=3)
        if len(seen) == 3:
            return ModelResponse(parts=[TextPart("done")])
        return parent(messages, info)

    child = Agent(FunctionModel(stream_function=worker), name="worker")
    agent = Agent(
        FunctionModel(lead),
        name="local_parent",
        capabilities=[SubAgents(agents=[SubAgent(child)], task_control=TaskControl())],
    )
    result = replies((await agent.run("delegate")).new_messages())
    assert "acceptance receipt" in result[0]
    assert "Cancelling task" in result[1]
    assert "finished (cancelled)" in result[2]
    assert cancelled.is_set()
    print("Without DBOS, the parent cancelled a live worker after its receipt.")


async def main() -> None:
    if os.environ.get("DBOS__CLOUD") == "true":
        raise RuntimeError("Only run this probe with a local DBOS instance.")
    for package in ("pydantic-ai-slim", "pydantic-ai-harness", "dbos"):
        print(package, version(package))
    await local_control()
    worker_calls: list[str] = []
    child_deps: list[str] = []

    async def worker(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        worker_calls.append("price")
        return ModelResponse(parts=[TextPart(f"quote-{len(worker_calls)}")])

    child = Agent(FunctionModel(worker), name="worker", deps_type=str)

    @child.instructions
    def observe_deps(ctx: RunContext[str]) -> str:
        child_deps.append(ctx.deps)
        return "Answer the query."

    agent = Agent(
        FunctionModel(parent),
        name="probe_parent",
        deps_type=str,
        capabilities=[
            SubAgents(agents=[SubAgent(child)], task_control=TaskControl()),
            DBOSDurability(parallel_execution_mode="sequential"),
        ],
    )

    @DBOS.workflow()
    async def probe() -> list[str]:
        # Fixed run IDs keep tool references stable when the fork changes workflow ID.
        first = await agent.run(
            "delegate", run_id="run-1", conversation_id="same", deps="parent-scope"
        )
        second = await agent.run(
            "inspect",
            deps="parent-scope",
            run_id="run-2",
            conversation_id="same",
            message_history=first.all_messages(),
        )
        return replies(first.new_messages()) + replies(second.new_messages())

    with tempfile.TemporaryDirectory() as directory:
        DBOS(
            config={
                "name": "delegation_probe",
                "system_database_url": f"sqlite:///{Path(directory) / 'probe.sqlite'}",
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        DBOS.launch()
        try:
            with (
                warnings.catch_warnings(record=True) as captured,
                SetWorkflowID("original"),
            ):
                warnings.simplefilter("always")
                result = await probe()
            print("With DBOS")
            print(*result, sep="\n")
            assert any(
                "runs a background delegation in the foreground" in str(w.message)
                for w in captured
            )
            assert result[0].endswith("(ok):\nquote-1")
            assert "nothing to cancel" in result[1]
            assert "finished (ok)" in result[2] and "quote-1" not in result[2]
            assert result[3].endswith("(ok):\nquote-2")
            assert task_id(result[0]) != task_id(result[3])
            assert result[4].count("not resumable") == 2
            assert "cannot resume" in result[5]
            assert "messages cannot reach" in result[6]
            assert "not started any tasks" in result[7]
            assert "Unknown task" in result[8]
            steps = await DBOS.list_workflow_steps_async("original")
            assert (
                sum(
                    step["function_name"].endswith("sub_agents.delegate")
                    for step in steps
                )
                == 2
            )
            assert len(worker_calls) == 2
            assert child_deps == ["parent-scope", "parent-scope"]
            print("Two distinct calls. Both children received the parent's deps.")
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore", message=".*runs a background delegation in the foreground"
                )
                handle = await DBOS.fork_workflow_async("original", len(steps))
                replay = await handle.get_result(polling_interval_sec=0.01)
            # check_task includes elapsed wall time. Compare its status separately.
            assert "finished (ok)" in replay[2]
            assert replay[:2] == result[:2] and replay[3:] == result[3:]
            assert len(worker_calls) == 2
            print("DBOS replay added zero worker calls.")
        finally:
            DBOS.destroy()


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), timeout=30))
