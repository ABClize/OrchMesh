"""Harness 0.83.0 and DBOS 3.9.0 against disposable PostgreSQL.

From the repo root, set PYTHONPATH=scripts/acceptance:apps/server/src and run
apps/server/.venv/bin/python -B .scratch/task-data-model/runtime_harness.py.
Uses the project's temporary database helper, no application DSN or provider.
"""

import asyncio
import json
import os
from collections.abc import AsyncIterator
from importlib.metadata import version
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import UUID

import asyncpg
from dbos import DBOS, SetWorkflowID
from orchmesh.config import ModelProfile
from orchmesh.platform import agent, history, transcript
from orchmesh.platform.coordination import Claim
from orchmesh.storage import Task, TaskInput
from postgres import connect, database
from pydantic import SecretStr
from pydantic_ai import (
    Agent,
    Conversation,
    DeferredToolRequests,
    ModelResolutionContext,
    models,
)
from pydantic_ai.capabilities import (
    AbstractCapability,
    Capability,
    CombinedCapability,
    ResolveModelId,
)
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)
from pydantic_ai.usage import UsageLimits
from pydantic_ai.workspaces import WorkspaceRef
from pydantic_ai_harness import DBOSDurability as HarnessDurability
from pydantic_ai_harness.boxlite_sandbox import BoxLiteSandbox, BoxLiteSandboxBackend
from pydantic_ai_harness.conversation_store import PostgresConversationStore
from pydantic_ai_harness.step_persistence import (
    PostgresStepStore,
    StepPersistence,
    continue_run,
)
from pytest import raises
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

OWNER = UUID(int=1)
ALIAS = "orchmesh:task"
CALLS: list[str] = []
QUESTION = {
    "questions": [
        {
            "header": "city",
            "question": "Where?",
            "options": [{"label": "A"}, {"label": "B"}],
        }
    ]
}


def profile(key: str) -> ModelProfile:
    return ModelProfile(
        key=key,
        name=key,
        id=f"model-{key}",
        base_url="https://example.invalid",
        api_key=SecretStr(""),
    )


def scripted(client: Any, route: ModelProfile, reasoning: str) -> FunctionModel:
    async def stream(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        names = {tool.name for tool in info.function_tools}
        assert "ask_user_question" in names and "tool_" + route.key in names
        assert {n for n in names if n.startswith("tool_")} == {"tool_" + route.key}
        assert "guide-" + route.key in (info.instructions or "")
        CALLS.append(route.key)
        if route.key == "ask" and len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    "ask_user_question", json.dumps(QUESTION), tool_call_id="q"
                )
            }
        else:
            yield route.id

    return FunctionModel(stream_function=stream, model_name=route.id)


def turn(tid: str, key: str) -> agent.Turn:
    return agent.Turn(
        token=Claim(tid, tid, OWNER, "chat", 1),
        model=profile(key).snapshot("default"),
        instructions="guide-" + key,
        prompt="probe",
        catalog=[
            {
                "name": "tool_" + key,
                "description": "Marker",
                "schema": {"type": "object", "properties": {}},
            }
        ],
        offset=0,
        timeout=30,
        request_limit=4,
    )


def resolve_alias(ctx: ModelResolutionContext[agent.Turn], model_id: str):
    if model_id != ALIAS:
        raise ValueError("Unexpected model")
    # Reuse the original endpoint snapshot check unchanged for this experiment.
    return agent.resolve(ctx, "orchmesh:" + ctx.deps.model["key"])


class Guide(AbstractCapability[agent.Turn]):
    def get_instructions(self) -> str:
        return "runtime guide"


def candidate(name: str, steps: PostgresStepStore):
    """Apply the small candidate change in memory. Keep the real toolsets and hooks."""

    def assemble(**options: Any):
        options.update(model=ALIAS, name=name)
        caps = options["capabilities"]
        assert isinstance(caps[0], ResolveModelId)
        caps[0] = ResolveModelId(resolve_alias)
        if name in ("plain_log", "frontier"):
            caps.append(
                StepPersistence(store=steps, capture_frontier=name == "frontier")
            )
        if name == "box":
            caps.append(BoxLiteSandbox())
        options["capabilities"] = [CombinedCapability(caps)]
        return Agent(**options)

    with patch.object(agent, "Agent", assemble):
        return agent.build()


async def exercise(dsn: str, pool: Any) -> None:
    assert HarnessDurability is DBOSDurability
    steps = PostgresStepStore(pool)
    store = PostgresConversationStore(pool, table="orchmesh_ai")
    assert await store.load("new", scope=str(OWNER)) is None
    engine = create_async_engine(dsn.replace("postgresql:", "postgresql+asyncpg:"))
    sessions = async_sessionmaker(engine)
    app = SimpleNamespace(
        settings=SimpleNamespace(resolve_model=profile),
        http=None,
        live={},
    )
    agents = {"original": agent.build()}
    with raises(UserError, match="needs to have a .model."):
        Agent(
            name="missing",
            deps_type=agent.Turn,
            capabilities=[ResolveModelId(resolve_alias), DBOSDurability()],
        )
    for name in ("alias", "plain_log", "frontier", "box"):
        agents[name] = candidate(name, steps)

    @DBOS.workflow()
    async def workspace_binding() -> None:
        # Only names are inspected. A test failure must never open a real box.
        high = BoxLiteSandbox()
        supported = WorkspaceRef(provider="boxlite", id="pydantic-ai-" + "0" * 32)
        assert high.backend(supported).ref == supported
        sandbox = SimpleNamespace(name="orch-probe-1")
        backend = BoxLiteSandboxBackend(sandbox=sandbox)
        assert backend.ref and backend.ref.id == sandbox.name
        with raises(ValueError, match="only uses boxes it created"):
            high.backend(backend.ref)
        with raises(UserError, match="no capability supplied workspaces"):
            await agents["alias"].run(
                "probe", deps=turn("probe", "blue"), workspace=backend
            )
        with raises(ValueError, match="only uses boxes it created"):
            await agents["box"].run(
                "probe", deps=turn("probe", "blue"), workspace=backend
            )

    @DBOS.workflow()
    async def invoke(
        kind: str, data: agent.Turn, previous: bytes | None = None, late: str = ""
    ) -> tuple[str, bytes, str]:
        runtime = agents[kind]
        tid = data.token.task_id
        conversation = (
            history.unpack(previous)
            if previous is not None
            else Conversation(conversation_id=tid, new_message_index=0)
        )
        if kind == "original":
            result = await agent.run(runtime, data, conversation, None)
        else:
            pending = conversation.deferred_tool_requests
            answers = (
                pending.build_results(calls={"q": {"city": ["A"]}}) if pending else None
            )
            additions = {
                "": Guide(),
                "StepPersistence": StepPersistence(store=steps),
                "Capability": Capability(instructions="runtime guide"),
            }
            try:
                result = await runtime.run(
                    data.prompt if answers is None else None,
                    conversation=conversation,
                    deferred_tool_results=answers,
                    deps=data,
                    instructions=data.instructions,
                    timeout=data.timeout,
                    usage_limits=UsageLimits(request_limit=data.request_limit),
                    capabilities=[additions[late]],
                )
            except UserError as error:
                assert late and f"not supported: {late}." in str(error)
                return "rejected", b"", ""
            except ValueError as error:
                assert "endpoint changed" in str(error)
                return "drift", b"", ""
        last = result.conversation.messages[-1]
        assert isinstance(last, ModelResponse) and last.model_name == data.model["id"]
        if isinstance(result.output, DeferredToolRequests):
            assert agent.actions(result.output)[0].kind == "question"
            assert result.conversation.deferred_tool_requests == result.output
        return (
            result.run_id,
            history.pack(result.conversation),
            result.output if isinstance(result.output, str) else "pending",
        )

    DBOS.launch()
    try:
        with (
            patch.object(agent, "current", return_value=app),
            patch.object(transcript, "current", return_value=app),
            patch.object(agent, "resolve_provider", scripted),
            patch.object(
                BoxLiteSandboxBackend,
                "get_sandbox",
                side_effect=AssertionError("no live box"),
            ),
        ):
            await workspace_binding()
            assert not CALLS
            print("BoxLite: backend accepted task name, high-level and DBOS rejected")
            await compare(invoke, steps, store, sessions, app)
    finally:
        await asyncio.to_thread(DBOS.destroy)
        await engine.dispose()


async def compare(
    invoke: Any,
    steps: PostgresStepStore,
    store: PostgresConversationStore,
    sessions: async_sessionmaker,
    app: SimpleNamespace,
) -> None:
    original, first, second = await asyncio.gather(
        invoke("original", turn("baseline", "red")),
        invoke("alias", turn("a", "red")),
        invoke("alias", turn("b", "blue")),
    )
    assert original[2] == first[2] == "model-red" and second[2] == "model-blue"
    count = len(CALLS)
    for extra in ("StepPersistence", "Capability"):
        assert (await invoke("alias", turn("c", "blue"), None, extra))[0] == "rejected"
    assert len(CALLS) == count
    print("alias: red/blue. Late Guide works. StepPersistence, Capability rejected")
    with SetWorkflowID("alias"):
        _, _, answer = await invoke("alias", turn("alias", "ask"))
    assert answer == "pending"
    recorded = await DBOS.list_workflow_steps_async("alias")
    count = len(CALLS)

    async def replay():
        fork = await DBOS.fork_workflow_async("alias", len(recorded))
        return await fork.get_result(polling_interval_sec=0.01)

    assert (await replay())[2] == "pending"
    with patch.object(app.settings, "resolve_model", return_value=profile("changed")):
        assert (await replay())[0] == "drift"
    assert len(CALLS) == count
    print(
        "alias DBOS steps",
        len(recorded),
        "replay: same profile=0 new calls, changed profile=rejected",
    )
    for name in ("plain_log", "frontier"):
        with SetWorkflowID(name):
            run_id, saved, outcome = await invoke(name, turn(name, "ask"))
        assert outcome == "pending"
        events = await steps.list_events(run_id=run_id)
        checkpoints = await steps.list_snapshots(
            run_id=run_id, include_interrupted=True
        )
        states = [(s.state, len(s.messages)) for s in checkpoints]
        assert events[-1].kind == "run_completed"
        assert await store.load(name, scope=str(OWNER)) is None
        if name == "plain_log":
            assert states == []
            with raises(LookupError):
                await continue_run(steps, run_id=run_id)
        else:
            assert states == [("complete", 1), ("interrupted", 2)]
            assert len(await continue_run(steps, run_id=run_id)) == 1
            assert (
                len(await continue_run(steps, run_id=run_id, include_interrupted=True))
                == 2
            )
        operations = await DBOS.list_workflow_steps_async(name)
        print(name, "pending", states, "DBOS steps", len(operations))

    task = Task(id="frontier", owner_id=OWNER, inputs=TaskInput(session_key="frontier"))
    data = history.unpack(saved)
    assert data.deferred_tool_requests and data.usage.requests == 1
    async with sessions.begin() as session:
        await session.execute(text("CREATE TABLE publication (id text PRIMARY KEY)"))

    # Counterexample: saving immediately on Agent.run return uses a different
    # connection, even when both stores point at the very same Postgres cluster.
    premature = history.unpack(saved)
    premature.conversation_id = "early"
    await store.save(premature, scope=str(OWNER))
    for tid in ("early", "frontier"):
        with raises(RuntimeError, match="abort"):
            async with sessions.begin() as session:
                await session.execute(
                    text("INSERT INTO publication VALUES (:id)"), {"id": tid}
                )
                if tid == "frontier":
                    await history.save(session, task, data)
                raise RuntimeError("abort")
    async with sessions.begin() as session:
        assert await session.scalar(text("SELECT count(*) FROM publication")) == 0
    assert await store.load("early", scope=str(OWNER)) is not None
    assert await store.load("frontier", scope=str(OWNER)) is None
    assert await steps.list_snapshots(run_id=run_id, include_interrupted=True)
    assert data.revision is None
    print("rollback: business=0, early history=1, joint history=0, step log retained")

    # Direct save mutates the in-memory object even if the outer transaction fails.
    stale = history.unpack(saved)
    with raises(RuntimeError, match="abort"):
        async with sessions.begin() as session:
            await (await history.store(session)).save(stale, scope=str(OWNER))
            raise RuntimeError("abort")
    assert stale.revision is not None
    with raises(ConversationConflict):
        await store.save(stale, scope=str(OWNER))
    async with sessions.begin() as session:
        await history.save(session, task, data)
        await session.execute(text("INSERT INTO publication VALUES ('frontier')"))
    assert data.revision is None
    async with sessions.begin() as session:
        loaded = await history.load(session, task, resuming=True)
    assert loaded.deferred_tool_requests and loaded.revision is not None
    _, final, output = await invoke(
        "alias", turn("frontier", "ask"), history.pack(loaded)
    )
    assert output == "model-ask"
    async with sessions.begin() as session:
        await history.save(session, task, history.unpack(final))
    result = await store.load("frontier", scope=str(OWNER))
    assert result and not result.deferred_tool_requests and result.usage.requests == 2
    assert len(result.messages) == 4
    print("retry: direct stale object rejected, scoped history resumed, requests=2")


async def main() -> None:
    if os.getenv("DBOS__CLOUD") == "true":
        raise RuntimeError("Local DBOS only")
    models.ALLOW_MODEL_REQUESTS = False
    for package, expected in (
        ("pydantic-ai-slim", "2.83.0"),
        ("pydantic-ai-harness", "0.83.0"),
        ("dbos", "3.9.0"),
    ):
        assert version(package) == expected
        print(package, expected)
    with database() as (container, password):
        dsn, client = connect(container, password)
        client.close()
        DBOS(
            config={
                "name": "runtime_harness",
                "system_database_url": dsn,
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        async with asyncpg.create_pool(dsn, min_size=1, max_size=4) as pool:
            await exercise(dsn, pool)


if __name__ == "__main__":
    asyncio.run(main())
