"""Offline Harness memory probes. --postgres adds one disposable local container."""

import argparse
import asyncio
import os
import secrets
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

import asyncpg
from orchmesh.platform.context import InputTooLarge, fit_history
from pydantic_ai import Agent, Conversation, DeferredToolRequests, RunContext, models
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.conversation_store import InMemoryConversationStore
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import (
    DataCapabilityPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
    UserSource,
)
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai_harness import Memory
from pydantic_ai_harness.conversation_search import ConversationStoreHistorySource
from pydantic_ai_harness.memory import (
    InMemoryMemoryStore,
    MemoryConflictError,
    MemoryOperationConflictError,
    MemorySnapshotPart,
    MemoryStore,
    PostgresMemoryStore,
    SqliteMemoryStore,
)
from pydantic_ai_harness.permissions import PermissionRule, Permissions

TOOLS = {"write_memory", "delete_memory", "read_memory", "search_memory"}
MAIN = "alice/main/MEMORY.md"
NOTE = "AlphaNote 今后采购报告先写结论"


@dataclass
class Observation:
    tools: set[str]
    requests: list[str]
    history: list[ModelMessage]
    waiting: bool

    @property
    def snapshots(self) -> list[MemorySnapshotPart]:
        return [
            p
            for m in self.history
            for p in m.parts
            if isinstance(p, MemorySnapshotPart)
        ]

    @property
    def receipt(self) -> ToolReturnPart:
        return next(
            p
            for m in reversed(self.history)
            for p in m.parts
            if isinstance(p, ToolReturnPart)
        )


async def run(
    *capabilities: Any,
    owner: str = "alice",
    agent: str = "writer",
    history: list[ModelMessage] | None = None,
    tool: str | None = None,
    args: dict[str, str] | None = None,
    run_id: str | None = None,
    answer: str = "OK",
) -> Observation:
    requests: list[str] = []
    tools: set[str] = set()

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        requests.append(str([m.parts for m in messages]))
        assert "AlphaNote" not in (info.instructions or "")
        tools.update(t.name for t in info.function_tools)
        if tool and len(requests) == 1:
            assert tool in tools
            return ModelResponse(parts=[ToolCallPart(tool, args or {}, "fixed-call")])
        return ModelResponse(parts=[TextPart(answer)])

    runner = Agent(
        FunctionModel(respond),
        name=agent,
        deps_type=str,
        capabilities=list(capabilities),
        output_type=[str, DeferredToolRequests],
    )
    result = await runner.run(
        "continue", deps=owner, user_id=owner, message_history=history, run_id=run_id
    )
    return Observation(
        tools,
        requests,
        result.all_messages(),
        isinstance(result.output, DeferredToolRequests),
    )


async def access() -> None:
    store = InMemoryMemoryStore(
        {
            "main/MEMORY.md": "common",
            MAIN: NOTE,
            "alice/main/source.md": "sidebody",
            "alice/other/MEMORY.md": "otherAgent",
            "bob/main/MEMORY.md": "otherUser",
        }
    )
    shared = Memory(store=store)
    assert "common" in (await run(shared)).requests[0]
    assert "common" in (await run(shared, owner="bob", agent="editor")).requests[0]
    scoped = Memory[str](store=store, namespace=lambda ctx: ctx.deps)
    alice = await run(scoped, agent="editor")
    bob = await run(scoped, owner="bob")
    assert NOTE in alice.requests[0] and "source.md" in alice.requests[0]
    assert all(
        s not in alice.requests[0] for s in ("otherAgent", "otherUser", "sidebody")
    )
    assert NOTE not in bob.requests[0] and "otherUser" in bob.requests[0]
    other = await run(Memory(store=store, namespace="alice", agent_name="other"))
    assert NOTE not in other.requests[0] and "otherAgent" in other.requests[0]
    print("PASS shared default, explicit namespace and agent_name, filenames only")

    quiet = Memory(store=store, namespace="alice", inject_memory=False)
    read = await run(quiet, tool="read_memory", args={"file": "source.md"})
    assert read.tools == TOOLS and not read.snapshots
    assert "sidebody" not in read.requests[0] and "sidebody" in read.requests[1]
    protected = await run(quiet, tool="delete_memory", args={"file": "MEMORY.md"})
    assert protected.receipt.outcome == "retried"
    assert await store.read(MAIN, max_chars=100) is not None
    await run(quiet, tool="delete_memory", args={"file": "source.md"})
    assert await store.read("alice/main/source.md", max_chars=100) is None
    after = await run(history=read.history)
    assert not after.tools and "sidebody" in after.requests[0]
    print("PASS injection off still reads/deletes, main protected, old return retained")


async def permissions() -> None:
    mode: Literal["ask", "deny"] | None
    for mode in (None, "ask", "deny"):
        store = InMemoryMemoryStore({MAIN: NOTE})
        rules = [PermissionRule(mode, tools=sorted(TOOLS))] if mode else []
        out = await run(
            Memory(store=store, namespace="alice"),
            Permissions("read-only", managed_rules=rules),
            tool="write_memory",
            args={"content": "additional"},
        )
        assert NOTE in out.requests[0] and out.tools == TOOLS
        assert out.waiting == (mode == "ask")
        current = await store.read(MAIN, max_chars=100)
        assert current and ("additional" in current.content) == (mode is None)
        if mode == "deny":
            assert out.receipt.outcome == "denied"
        print("PASS read-only", mode, "saved", mode is None, "pending", out.waiting)


async def retention() -> None:
    store = InMemoryMemoryStore({MAIN: NOTE})
    memory = Memory(store=store, namespace="alice")
    first = await run(memory)
    same = await run(memory, history=first.history)
    assert len(first.snapshots) == len(same.snapshots) == 1
    try:
        replace(first.snapshots[0], scope="request")
    except UserError as error:
        assert "InstructionCapabilityPart" in str(error)
    else:
        raise AssertionError("Data accepted request scope")

    found = await run(memory, tool="search_memory", args={"query": "采购报告"})
    assert len(payload(found)["matches"]) == 1
    file = await store.read(MAIN, max_chars=100)
    assert file
    await store.delete(MAIN, expected_version=file.version)
    empty = await run(memory, history=same.history)
    assert [NOTE in p.content for p in empty.snapshots] == [True, False]
    assert "empty" in empty.snapshots[-1].content and NOTE in empty.requests[0]
    assert NOTE in (await run(history=empty.history)).requests[0]
    assert NOTE not in (await run(memory)).requests[0]
    print("PASS snapshots 1/1/2, data rejects request scope, fresh history clear")

    # No tool calls here. The only occurrence is in the old snapshot.
    conversations = InMemoryConversationStore()
    await conversations.save(Conversation(messages=empty.history), scope="alice")
    source = ConversationStoreHistorySource(conversations, conversation_scope="alice")
    counts = []
    for query in ("AlphaNote", "采购报告", "今后采购报告先写结论"):
        results = await source.search(
            query, conversation_id=None, run_id=None, limit=5, context_lines=0
        )
        counts.append(len(list(results)))
    assert counts == [1, 0, 1]
    print("PASS memory substring 1, historical BM25 marker/substring/full", counts)


@dataclass(kw_only=True)
class PreferencePart(DataCapabilityPart[str], namespace="probe", tag="preference"):
    """Synthetic user-authored data with a distinct label in the rendered request."""


@dataclass
class RequestPreferences(AbstractCapability[str]):
    """Only the copy sent to the model gets a preference. No mutation of history."""

    authorized: dict[str, str]

    async def before_model_request(
        self, ctx: RunContext[str], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        text = self.authorized.get(ctx.deps)
        if not text:
            return request_context
        messages = list(request_context.messages)
        for i in reversed(range(len(messages))):
            msg = messages[i]
            if isinstance(msg, ModelRequest) and msg.run_id == ctx.run_id:
                for j, part in enumerate(msg.parts):
                    if isinstance(part, UserPromptPart):
                        parts = list(msg.parts)
                        parts.insert(
                            j, PreferencePart(content=text, source=UserSource())
                        )
                        messages[i] = replace(msg, parts=parts)
                        return replace(request_context, messages=messages)
        return request_context


async def request_view() -> None:
    allow = RequestPreferences(authorized={"alice": NOTE})
    revoke = RequestPreferences(authorized={})
    seen = await run(
        allow, Memory(inject_memory=False), tool="search_memory", args={"query": "test"}
    )
    assert [request.count(NOTE) for request in seen.requests] == [1, 1]
    assert 'kind="probe.preference"' in seen.requests[0]
    assert NOTE not in str(seen.history)
    assert NOTE not in (await run(revoke, history=seen.history)).requests[0]
    assert NOTE not in (await run(allow, owner="bob")).requests[0]
    echo = await run(allow, answer=NOTE)
    assert NOTE in (await run(revoke, history=echo.history)).requests[0]
    print("PASS request copies [1, 1], history 0, revoked 0, echoed response 1")


async def window_boundary() -> None:
    model = {"context_window": 1024, "max_output_tokens": 192}
    old: list[ModelMessage] = [
        ModelRequest.user_text_prompt("old " * 5000),
        ModelResponse(parts=[TextPart("ack")]),
    ]
    question = ModelRequest.user_text_prompt("goal")
    assert fit_history(model, [*old, question], [], len(old)) == 2
    first = await run(Memory(store=InMemoryMemoryStore({"main/MEMORY.md": NOTE})))
    for data in (first.snapshots[0], PreferencePart(content=NOTE, source=UserSource())):
        prefixed = replace(question, parts=[data, *question.parts])
        assert fit_history(model, [prefixed], [], 0) == 0
        try:
            fit_history(model, [*old, prefixed], [], len(old))
        except InputTooLarge:
            pass
        else:
            raise AssertionError("Recheck fit_history's first-part assumption")
    print("PASS reproduced missed cut for both data parts despite request fitting")


async def receipts(factory: Callable[[], MemoryStore]) -> None:
    path = "main/MEMORY.md"

    async def write(run_id: str, text: str, author: str) -> Observation:
        memory = Memory(store=factory(), write_metadata={"by": author})
        return await run(
            memory, tool="write_memory", args={"content": text}, run_id=run_id
        )

    initial = await write("run-one", NOTE, "writer-one")
    assert not payload(initial)["replayed"]
    replay = await write("run-one", NOTE, "writer-two")
    assert payload(replay)["replayed"]
    before = await factory().read(path, max_chars=100)
    assert before and before.metadata == {"by": "writer-one"}
    assert "writer-one" not in replay.requests[0]
    try:
        await write("run-one", "changed", "writer-two")
    except MemoryOperationConflictError:
        pass
    else:
        raise AssertionError("Repeated operation accepted different arguments")
    again = await write("run-two", NOTE, "writer-two")
    assert not payload(again)["replayed"]
    current = await factory().read(path, max_chars=100)
    assert current and current.content.count(NOTE) == 2
    assert current.metadata == {"by": "writer-two"}
    try:
        await factory().delete(path, expected_version=before.version)
    except MemoryConflictError:
        pass
    else:
        raise AssertionError("Stale version deleted the latest file")
    await factory().delete(path, expected_version=current.version)
    late = await write("run-two", NOTE, "writer-three")
    assert payload(late)["replayed"]
    assert await factory().read(path, max_chars=100) is None
    print(
        type(factory()).__name__,
        "PASS replay, conflict, new run, stale delete, late replay",
    )


async def postgres() -> None:
    # No app configuration, DB URL, existing container or mounted user volume.
    password = secrets.token_hex(24)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "-d",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-e",
            "POSTGRES_PASSWORD",
            "-p",
            "127.0.0.1::5432",
            "postgres:16.10",
        ],
        text=True,
        env={**os.environ, "POSTGRES_PASSWORD": password},
    ).strip()
    try:
        port = (
            subprocess.check_output(
                ["docker", "port", container, "5432/tcp"], text=True
            )
            .strip()
            .split(":")[-1]
        )
        for _ in range(60):
            if not subprocess.call(
                ["docker", "exec", container, "pg_isready", "-q", "-h", "127.0.0.1"]
            ):
                break
            await asyncio.sleep(0.25)
        async with asyncpg.create_pool(
            host="127.0.0.1",
            port=int(port),
            user="postgres",
            database="postgres",
            password=password,
            min_size=1,
            max_size=3,
            ssl=False,
        ) as pool:
            await receipts(lambda: PostgresMemoryStore(pool))
            async with pool.acquire() as conn:
                await conn.execute("CREATE TEMP TABLE business (id int)")
                tx = conn.transaction()
                await tx.start()
                await conn.execute("INSERT INTO business VALUES (1)")
                memory = Memory(store=PostgresMemoryStore(pool), namespace="alice")
                await run(memory, tool="write_memory", args={"content": NOTE})
                await tx.rollback()
                assert await conn.fetchval("SELECT count(*) FROM business") == 0
                file = await PostgresMemoryStore(pool).read(MAIN, max_chars=100)
                assert file and NOTE in file.content
                hit = await run(
                    memory, tool="search_memory", args={"query": "采购报告"}
                )
                assert len(payload(hit)["matches"]) == 1
                print("PASS rolled back business row 0, separate memory write 1, hit 1")
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container], check=True, stdout=subprocess.PIPE
        )


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres", action="store_true")
    options = parser.parse_args()
    with models.override_allow_model_requests(False), TemporaryDirectory() as tmp:
        await access()
        await permissions()
        await retention()
        await request_view()
        await window_boundary()
        await receipts(lambda: SqliteMemoryStore(database=Path(tmp) / "test.db"))
        if options.postgres:
            await postgres()


def payload(observation: Observation) -> dict[str, Any]:
    value = observation.receipt.content
    assert isinstance(value, dict)
    return value


if __name__ == "__main__":
    asyncio.run(main())
