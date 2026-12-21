"""Local Pydantic AI + DBOS compaction probe. Run from the repository root.

apps/server/.venv/bin/python .scratch/task-data-model/window_compaction.py
"""

import asyncio
import json
import os
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from dbos import DBOS, SetWorkflowID
from orchmesh.platform import agent, history, transcript
from orchmesh.platform.context import InputTooLarge, fit_history
from orchmesh.platform.coordination import Claim
from pydantic_ai import Agent, Conversation, DeferredToolRequests, RunContext, models
from pydantic_ai.capabilities import AbstractCapability, CompactionThreshold
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    AgentStreamEvent,
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
    repair_messages,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.usage import RunUsage, UsageLimits
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.compaction import (
    ClearToolResults,
    FallbackCompaction,
    SlidingWindowCompaction,
    SummarizingCompaction,
    TieredCompaction,
    compact_now,
)
from pydantic_ai_harness.conversation_store import SqliteConversationStore
from pydantic_ai_harness.tool_output_limits import Band, ToolOutputLimits, Truncate

OLD = "source_marker " + "data " * 4000
SUMMARY = "summary_marker"
SCOPE = "probe-owner"
ASK = "ask_user_question"
SMALL = {"context_window": 2048}
INHERIT = (
    "plain",
    "summary",
    "slide",
    "clear",
    "projection",
    "tiered",
    "tiered_default",
    "fallback",
    "flat",
)
SUMMARIZING = {"summary", "tiered", "tiered_default", "fallback", "flat"}
NESTED = {"tiered", "tiered_default", "fallback"}


def seed() -> Conversation:
    return Conversation(
        conversation_id="source",
        new_message_index=0,
        messages=[
            ModelRequest.user_text_prompt("first"),
            ModelResponse([TextPart("initial answer")]),
            ModelRequest.user_text_prompt("constraints"),
            ModelResponse([ToolCallPart("read", {}, "old")]),
            ModelRequest([ToolReturnPart("read", OLD, "old")]),
            ModelResponse([TextPart("read complete")]),
        ],
    )


@dataclass(frozen=True)
class View:
    count: int
    users: tuple[str, ...]
    calls: tuple[str, ...]
    replies: tuple[str, ...]
    raw: bool
    cleared: bool
    notes: tuple[str, ...]


def view(messages: list[ModelMessage]) -> View:
    parts = [p for m in messages for p in m.parts]
    replies = [p for p in parts if isinstance(p, ToolReturnPart)]
    return View(
        len(messages),
        tuple(str(p.content) for p in parts if isinstance(p, UserPromptPart)),
        tuple(p.tool_call_id for p in parts if isinstance(p, ToolCallPart)),
        tuple(p.tool_call_id for p in replies),
        any(p.content == OLD for p in replies),
        any(p.content == "[tool result cleared]" for p in replies),
        tuple(str(p.content) for p in parts if isinstance(p, CompactionPart)),
    )


# These record real calls only. Model behavior depends on messages, never counters.
sent: list[View] = []
summaries: list[bool] = []
events: list[str] = []


def read() -> str:
    return OLD


def summarize(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    summaries.append("source_marker" in str(messages))
    return ModelResponse([TextPart(SUMMARY)])


async def answer(
    messages: list[ModelMessage], info: AgentInfo
) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
    snapshot = view(messages)
    sent.append(snapshot)
    if snapshot.users[-1:] == ("large",) and "fresh" not in snapshot.replies:
        yield {0: DeltaToolCall("read", "{}", tool_call_id="fresh")}
    elif snapshot.users[-1:] == ("question",) and "ask" not in snapshot.replies:
        question = {
            "header": "报价",
            "question": "是否含税？",
            "options": [{"label": "含税"}, {"label": "未税"}],
        }
        yield {
            0: DeltaToolCall(
                ASK, json.dumps({"questions": [question]}), tool_call_id="ask"
            )
        }
    else:
        yield "done"


async def observe(
    ctx: RunContext[agent.Turn], stream: AsyncIterable[AgentStreamEvent]
) -> None:
    async for event in stream:
        events.append(event.event_kind)


class Inspect(agent.InspectRequest):
    """Use the project's before hook unchanged, skip its dependency on a live UI."""

    async def after_model_request(self, ctx, *, request_context, response):
        return response


def summary_time(log: Conversation) -> str:
    (stamp,) = [
        (p.metadata or {})["pydantic-ai-harness.compaction.summary.created_at"]
        for m in log.messages
        for p in m.parts
        if isinstance(p, CompactionPart)
    ]
    return stamp


async def check_replay(kind: str, log: Conversation) -> None:
    steps = await DBOS.list_workflow_steps_async(kind)
    names = [s["function_name"].removeprefix("window_" + kind + "__") for s in steps]
    top = kind not in NESTED
    assert ("capability__summarizing_compaction.summarize" in names) == top
    assert ("model.request" in names) == (kind == "tiered_default")
    last = next(
        s["function_id"]
        for s in steps
        if s["function_name"].endswith("model.request_stream")
    )
    sent.clear()
    summaries.clear()
    handle = await DBOS.fork_workflow_async(kind, last)
    replay = await asyncio.wait_for(handle.get_result(), 15)
    assert replay is not None and len(sent) == 1 and sent[0].notes == (SUMMARY,)
    assert summaries == ([True] if kind in {"tiered", "fallback"} else [])
    same = summary_time(log) == summary_time(history.unpack(replay[0]))
    assert same == top
    print(
        "fork",
        kind,
        "steps",
        names,
        "summary calls",
        len(summaries),
        "same timestamp",
        same,
    )


def build(kind: str):
    caps: list[AbstractCapability[agent.Turn]] = [
        DBOSDurability(
            parallel_execution_mode="sequential", event_stream_handler=observe
        ),
        AskUser(answerer=None),
    ]
    if kind not in {"plain", "projection"}:
        caps.append(CompactionThreshold(tokens=256))
        if kind in {"summary", "blocked", "limited"}:
            caps.append(
                SummarizingCompaction(model=FunctionModel(summarize), keep_messages=1)
            )
        if kind in {"flat", "tiered", "tiered_default", "fallback"}:
            pair = [
                ClearToolResults(keep_pairs=3),
                SummarizingCompaction(
                    model=None
                    if kind == "tiered_default"
                    else FunctionModel(summarize),
                    keep_messages=1,
                ),
            ]
            if kind in {"tiered", "tiered_default"}:
                caps.append(TieredCompaction(tiers=pair, target_tokens=2048))
            elif kind == "fallback":
                caps.append(FallbackCompaction(fallback_chain=pair))
            else:
                caps.extend(pair)
        if kind == "clear":
            caps.append(ClearToolResults(keep_turns=0, tools=["read"]))
        if kind == "slide":
            # Nominal cut is immediately between a call and its result.
            caps.append(SlidingWindowCompaction(keep_messages=3))
    if kind == "limited":
        caps.append(
            ToolOutputLimits(
                tools=["read"], bands=[Band(over=512, action=Truncate(max_chars=256))]
            )
        )
    caps.append(Inspect())
    return Agent(
        FunctionModel(summarize, stream_function=answer),
        deps_type=agent.Turn,
        output_type=[str, DeferredToolRequests],
        tools=[read],
        name="window_" + kind,
        capabilities=caps,
    )


async def probe(directory: Path) -> None:
    store = SqliteConversationStore(database=directory / "history.sqlite")
    await store.save(seed(), scope=SCOPE)
    agents = {kind: build(kind) for kind in (*INHERIT, "blocked", "limited")}

    @DBOS.step()
    async def preview(data: bytes, prompt: str) -> bytes:
        # Experiment only. Apply the strategy to a *closed*, inherited branch
        # before fit_history. Preserve each original entry in the store.
        source = history.unpack(data)
        assert source.new_message_index == len(source.messages)
        assert not source.deferred_tool_requests
        candidate = ModelRequest.user_text_prompt(prompt, instructions="probe policy")
        assert (
            fit_history(SMALL, source.messages + [candidate], [], len(source.messages))
            == 6
        )
        shortened = await compact_now(
            ClearToolResults(keep_pairs=0, tools=["read"]),
            source.messages,
            model=FunctionModel(summarize, stream_function=answer),
        )
        cleaned = repair_messages(shortened, repair_last_response=False)
        # Only valid for this fixture. Never assume one-to-one for arbitrary histories.
        assert len(cleaned) == len(source.messages)
        assert view(cleaned).cleared and view(source.messages).raw
        assert fit_history(SMALL, cleaned + [candidate], [], len(cleaned)) == 0
        print(
            "projection raw/shortened/normalized",
            len(source.messages),
            len(shortened),
            len(cleaned),
        )
        return history.pack(
            replace(source, messages=cleaned, new_message_index=len(cleaned))
        )

    @DBOS.workflow()
    async def turn(kind: str, data: bytes, prompt: str, limit: int, offset: int):
        if kind == "projection":
            data = await preview(data, prompt)
        conversation = history.unpack(data)
        pending = conversation.deferred_tool_requests
        answers = None
        if pending:
            (action,) = agent.actions(pending)
            assert action.call_id == "ask"
            answers = pending.build_results(calls={"ask": {"报价": ["含税"]}})
        deps = agent.Turn(
            Claim("task", "root", UUID(int=1), conversation.conversation_id, 1),
            SMALL
            if kind in {"blocked", "limited", "projection"}
            else {"context_window": 65536},
            "probe policy",
            prompt,
            [],
            offset,
            60,
            limit,
        )
        try:
            result = await agents[kind].run(
                None if pending else prompt,
                deps=deps,
                instructions=deps.instructions,
                conversation=conversation,
                deferred_tool_results=answers,
                usage_limits=UsageLimits(request_limit=limit),
            )
        except InputTooLarge:
            return None
        assert (
            isinstance(result.output, DeferredToolRequests)
            if prompt == "question"
            else result.output == "done"
        )
        return (
            history.pack(result.conversation),
            view(result.all_messages()),
            view(result.new_messages()),
            [
                (c.handler, c.messages_before, c.messages_after)
                for c in result.compactions
            ],
        )

    async def run(
        key: str,
        kind: str,
        source: Conversation,
        prompt: str,
        limit: int = 10,
        offset: int | None = None,
    ):
        sent.clear()
        summaries.clear()
        events.clear()
        if offset is None:
            offset = len(source.messages)
        with SetWorkflowID(key):
            result = await turn(kind, history.pack(source), prompt, limit, offset)
        if result is None:
            assert kind == "blocked" and len(sent) == 1 and not summaries
            assert "function_tool_result" in events and "compaction_end" not in events
            print(key, "InputTooLarge after read, before second request")
            return None
        packed, all_messages, new, compactions = result
        log = history.unpack(packed)
        assert log.revision == source.revision
        assert len(sent) == (2 if kind == "limited" else 1)
        assert new.count == (4 if kind == "limited" else 2)
        if kind in SUMMARIZING and limit > 1:
            assert summaries == [True] and sent[0].notes == (SUMMARY,)
            assert not sent[0].raw and view(log.messages).raw
            assert log.usage.requests == (4 if prompt == "resume" else 2)
            assert len(compactions) == 1 and "compaction_end" in events
            if prompt == "current":
                assert compactions[0][1:] == (7, 2)
                assert new.users == ("current",) and all_messages.count == 3
                # The current panel projects the full prefix and has no CompactionPart.
                panel = str(transcript.project(log.messages[:-1]))
                assert "source_marker" in panel and SUMMARY not in panel
        else:
            assert not summaries
        if prompt == "current":
            assert log.new_message_index == 6
            if kind in {"plain", "slide", "clear", "projection"}:
                assert sent[0].calls == sent[0].replies == ("old",)
                assert sent[0].raw == (kind in {"plain", "slide"})
                assert sent[0].cleared == (kind in {"clear", "projection"})
            if kind == "slide":
                assert sent[0].users == ("first", "current") and compactions[0][1:] == (
                    7,
                    6,
                )
            if kind == "clear":
                assert view(log.messages).replies == ("old", "old")
                assert view(log.messages).raw and view(log.messages).cleared
            if limit == 1:
                assert not compactions and sent[0].raw and log.usage.requests == 1
        if prompt == "follow":
            assert log.new_message_index == 8
            if kind == "projection":
                assert (
                    sent[0].cleared
                    and not sent[0].raw
                    and "constraints" in sent[0].users
                )
            if kind == "clear":
                assert sent[0].raw and sent[0].replies == ("old", "old")
        print(
            key,
            "all/new/log",
            all_messages.count,
            new.count,
            len(log.messages),
            "index",
            log.new_message_index,
            "requests",
            log.usage.requests,
            "compact",
            compactions,
        )
        return log

    DBOS(
        config={
            "name": "window_compaction",
            "system_database_url": f"sqlite:///{directory / 'dbos.sqlite'}",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    DBOS.launch()
    try:
        for kind in INHERIT:
            source = await store.fork("source", new_conversation_id=kind, scope=SCOPE)
            log = await run(kind, kind, source, "current")
            assert log is not None
            own = history.window(log, 6)
            await store.save(
                history.window(own, own.new_message_index or 0), scope=SCOPE
            )
            child = await store.fork(
                kind, new_conversation_id="child-" + kind, scope=SCOPE
            )
            child.usage = RunUsage()
            assert view(child.messages).raw
            follow = await run("follow-" + kind, kind, child, "follow")
            assert follow is not None
            if kind in {"plain", "projection"}:
                own = history.window(follow, len(child.messages))
                assert len(own.messages) == 2 and own.new_message_index == 0
                await store.save(own, scope=SCOPE)
                saved = await store.load(child.conversation_id, scope=SCOPE)
                assert saved and len(saved.messages) == 10
                final = view(saved.messages)
                assert final.raw and not final.notes and not final.cleared
                assert final.calls == final.replies == ("old",)
            else:
                assert len(child.messages) == (10 if kind == "clear" else 9)
                assert (
                    len(repair_messages(child.messages, repair_last_response=False))
                    == 8
                )
                try:
                    history.window(follow, len(child.messages))
                except ValueError as error:
                    assert str(error) == "Invalid stored history boundary"
                    print(
                        "expected",
                        kind,
                        error,
                        len(child.messages),
                        follow.new_message_index,
                    )
                else:
                    raise AssertionError(
                        f"{kind} unexpectedly accepted an outdated offset"
                    )
            if kind in SUMMARIZING:
                await check_replay(kind, log)
        source = await store.fork("source", new_conversation_id="ask", scope=SCOPE)
        pending = await run("pause", "summary", source, "question")
        assert pending and pending.deferred_tool_requests
        await store.save(
            history.window(pending, pending.new_message_index or 0), scope=SCOPE
        )
        resumed = await store.load("ask", scope=SCOPE)
        assert resumed
        done = await run("resume", "summary", resumed, "resume", offset=6)
        assert done and not done.deferred_tool_requests
        assert sent[0].calls == sent[0].replies == ("ask",) and not sent[0].users
        own = history.window(done, 6)
        assert own.new_message_index == 2
        await store.save(history.window(own, own.new_message_index), scope=SCOPE)
        finished = await store.load("ask", scope=SCOPE)
        assert (
            finished
            and not finished.deferred_tool_requests
            and finished.usage.requests == 4
        )
        assert (
            view(finished.messages).calls
            == view(finished.messages).replies
            == ("old", "ask")
        )
        await run("budget", "summary", source, "current", limit=1)
        fresh = Conversation(conversation_id="large", new_message_index=0)
        assert await run("blocked", "blocked", fresh, "large") is None
        limited = await run("limited", "limited", fresh, "large")
        assert limited and not summaries and limited.usage.requests == 2
        assert sent[1].calls == sent[1].replies == ("fresh",)
        (body,) = [
            p.content
            for m in limited.messages
            for p in m.parts
            if isinstance(p, ToolReturnPart)
        ]
        assert isinstance(body, str) and len(body) == 256 and "truncated" in body
        print("ToolOutputLimits characters", len(OLD), len(body))
        print("PASS")
    finally:
        DBOS.destroy()


if __name__ == "__main__":
    assert os.getenv("DBOS__CLOUD") != "true" and __debug__
    for package, expected in (
        ("pydantic-ai-slim", "2.83.0"),
        ("pydantic-ai-harness", "0.83.0"),
        ("dbos", "3.9.0"),
    ):
        assert version(package) == expected
    with models.override_allow_model_requests(False), TemporaryDirectory() as directory:
        asyncio.run(probe(Path(directory)))
