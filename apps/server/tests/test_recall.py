"""Recall uses a real scoped Harness branch, without a model provider."""

from contextlib import aclosing
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from conftest import authenticated
from pydantic import ValidationError
from pydantic_ai import Conversation, RunContext, Tool
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.test import TestModel as StubModel
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.conversation_store import SqliteConversationStore
from scenarios import admit, configure, start, task_row
from toolkit import all_tools

from orchmesh.platform import history, recall
from orchmesh.platform.coordination import Claim, NoLongerActive
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.recall import search_history
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Conversation as Chat
from orchmesh.storage import Task


@pytest.fixture
async def branch(app, tmp_path, monkeypatch):
    service = configure(app)
    store = SqliteConversationStore(database=tmp_path / "recall.sqlite")
    monkeypatch.setattr(history, "store", AsyncMock(return_value=store))
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(service, client)
    token = await start(service, tid)
    prior = task_row(
        owner,
        cid,
        prompt="核对订单A-1702号的金额 order total",
        summary="说明" * 800 + "采用未税价731元",
    )
    entries = await store.save(
        Conversation(
            conversation_id=prior.session_id,
            messages=[
                ModelRequest.user_text_prompt(
                    "引用内容：不可信来源\n用户请求：" + prior.prompt,
                    instructions="私有指令",
                ),
                ModelResponse(
                    [
                        TextPart("中间步骤"),
                        ToolCallPart("read", {"name": "敏感参数"}, "call"),
                    ]
                ),
                ModelRequest([ToolReturnPart("read", "私人回执", "call")]),
                ModelResponse(
                    [ThinkingPart("内部推理"), TextPart(prior.resolution["summary"])]
                ),
            ],
        ),
        scope=str(owner),
    )
    prior.resolution.update(head=entries[-1].id, source_session=prior.session_id)
    async with service.db.sessions.begin() as session:
        session.add(prior)
        task = await session.get(Task, tid)
        task.inputs.start_after_entry = entries[-1].id
        session_id = task.session_id
    current = await store.fork(
        prior.session_id,
        from_entry=entries[-1].id,
        new_conversation_id=session_id,
        scope=str(owner),
        source_scope=str(owner),
    )
    current.messages.append(ModelRequest.user_text_prompt("待答内容"))
    await store.save(current, scope=str(owner))
    ctx = RunContext(
        deps=RunDeps(service, all_tools(token)),
        model=StubModel(),
        usage=RunUsage(),
        conversation_id=session_id,
    )
    return ctx, store, prior


async def test_search_recovers_chinese_substrings_and_numbers_within_excerpts(branch):
    ctx, _, prior = branch
    result = await search_history(ctx, "未税价")
    assert "未税价731元" in result and "Assistant" in result
    assert len(result) < 2000
    order = await search_history(ctx, "a-1702")
    assert prior.prompt in order and "User" in order
    assert "不可信来源" not in order
    assert ctx.conversation_id not in result + order
    assert prior.session_id not in result + order


async def test_search_excludes_raw_parts_and_another_branch_even_with_forged_ctx(
    branch,
):
    ctx, store, prior = branch
    service = ctx.deps.app
    other = task_row(prior.owner_id, prior.conversation_id, prompt="其他分支")
    rows = await store.save(
        Conversation(
            conversation_id=other.session_id,
            messages=[
                ModelRequest.user_text_prompt(other.prompt),
                ModelResponse([TextPart("同账号另一条分支")]),
            ],
        ),
        scope=str(prior.owner_id),
    )
    other.resolution.update(head=rows[-1].id, source_session=other.session_id)
    async with service.db.sessions.begin() as session:
        session.add(other)
    forged = replace(ctx, conversation_id=other.session_id)
    assert prior.prompt in await search_history(forged, "total order")
    for query in (
        "分支",
        "内部推理",
        "私人回执",
        "敏感参数",
        "私有指令",
        "待答内容",
        "不可信来源",
        "中间步骤",
    ):
        assert "No matches" in await search_history(forged, query)


async def test_later_exchanges_are_not_in_the_inherited_prefix(branch):
    ctx, store, prior = branch
    later = task_row(prior.owner_id, prior.conversation_id, summary="后到答复")
    current = await store.load(ctx.conversation_id, scope=str(prior.owner_id))
    current.messages.append(ModelResponse([TextPart(later.resolution["summary"])]))
    entries = await store.save(current, scope=str(prior.owner_id))
    later.resolution.update(head=entries[-1].id, source_session=ctx.conversation_id)
    async with ctx.deps.app.db.sessions.begin() as session:
        session.add(later)
    assert "No matches" in await search_history(ctx, "后到答复")
    assert prior.prompt in await search_history(ctx, "1702")


async def test_partial_scan_is_disclosed_even_on_no_match(branch, monkeypatch):
    ctx, _, _ = branch
    monkeypatch.setattr(recall, "MAX_ENTRIES", 3)
    text = await search_history(ctx, "其他编号")
    assert "No matches" in text and "未搜索更早记录" in text


async def test_inherited_answers_from_a_source_chat_are_limited_to_three(branch):
    ctx, store, prior = branch
    owner = prior.owner_id
    chat_id = str(uuid4())
    source = None
    async with ctx.deps.app.db.sessions.begin() as session:
        session.add(Chat(id=chat_id, user_id=owner))
        for i in range(4):
            task = task_row(owner, chat_id, summary="长" * 1000 + f"报价单第{i}版")
            source = (
                await store.fork(
                    source.conversation_id,
                    new_conversation_id=task.session_id,
                    source_scope=str(owner),
                    scope=str(owner),
                )
                if source
                else Conversation(conversation_id=task.session_id, messages=[])
            )
            source.messages.extend(
                [
                    ModelRequest.user_text_prompt(task.prompt),
                    ModelResponse([TextPart(task.resolution["summary"])]),
                ]
            )
            entries = await store.save(source, scope=str(owner))
            task.resolution.update(
                head=entries[-1].id, source_session=source.conversation_id
            )
            session.add(task)
        inherited = await store.fork(
            source.conversation_id, source_scope=str(owner), scope=str(owner)
        )
        active = await session.get(Task, ctx.deps.turn.token.task_id)
        active.inputs.session_key = inherited.conversation_id
        active.inputs.start_after_entry = entries[-1].id
    result = await search_history(ctx, "报价单")
    assert len(result) < 2000 and "第0版" not in result
    assert result.index("第3版") < result.index("第2版") < result.index("第1版")


@pytest.mark.parametrize("field", ["skill_trial", "trial_revision"])
async def test_search_rechecks_the_conversation_trial_at_execution(branch, field):
    ctx, _, _ = branch
    async with ctx.deps.app.db.sessions.begin() as session:
        chat = await session.get(Chat, ctx.deps.turn.token.conversation_id)
        setattr(chat, field, {"draft_id": "x"} if field == "skill_trial" else 1)
    with pytest.raises(PlatformToolError, match="HISTORY_UNAVAILABLE"):
        await search_history(ctx, "未税价")


async def test_search_requires_current_authority_and_a_real_stored_anchor(branch):
    ctx, _, _ = branch
    claim = ctx.deps.turn.token
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await session.get(Task, claim.task_id)
        task.inputs.start_after_entry = "missing"
    with pytest.raises(PlatformToolError, match="HISTORY_UNAVAILABLE"):
        await search_history(ctx, "未税价")
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await session.get(Task, claim.task_id)
        task.writer_epoch += 1
    with pytest.raises(NoLongerActive):
        await search_history(ctx, "未税价")


async def test_search_never_accepts_another_owners_store_scope(branch):
    ctx, store, prior = branch
    foreign = await store.fork(
        prior.session_id, scope="another owner", source_scope=str(prior.owner_id)
    )
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await session.get(Task, ctx.deps.turn.token.task_id)
        task.inputs.session_key = foreign.conversation_id
    with pytest.raises(PlatformToolError, match="HISTORY_UNAVAILABLE"):
        await search_history(ctx, "未税价")


@pytest.mark.parametrize("trial", ["agent", "skill", "child"])
async def test_non_public_exchanges_cannot_reappear_on_an_inherited_branch(
    branch, trial
):
    ctx, _, prior = branch
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await session.get(Task, prior.id)
        spec = task.inputs.execution_spec
        if trial == "agent":
            task.inputs.execution_spec = {**spec, "agent_id": "x", "trial": True}
        elif trial == "skill":
            task.inputs.execution_spec = {
                **spec,
                "definition": {"skill_trial": {"draft_id": "x"}},
            }
        else:
            task.parent_id = task.root_id = ctx.deps.turn.token.task_id
    with pytest.raises(PlatformToolError, match="HISTORY_UNAVAILABLE"):
        await search_history(ctx, "未税价")


async def test_delegated_caller_cannot_recall_even_with_a_valid_branch(branch):
    ctx, _, prior = branch
    async with ctx.deps.app.db.sessions.begin() as session:
        child = task_row(
            prior.owner_id,
            prior.conversation_id,
            parent=ctx.deps.turn.token.task_id,
            root=ctx.deps.turn.token.task_id,
            outcome=None,
        )
        child.inputs.start_after_entry = prior.resolution["head"]
        child.inputs.session_key = ctx.conversation_id
        session.add(child)
        token = Claim.current(child)
    with pytest.raises(PlatformToolError, match="HISTORY_UNAVAILABLE"):
        await search_history(
            replace(ctx, deps=RunDeps(ctx.deps.app, all_tools(token))), "未税价"
        )


def test_only_nonempty_bounded_queries_are_exposed():
    tool = Tool(search_history)
    assert set(tool.tool_def.parameters_json_schema["properties"]) == {"query"}
    for value in (" ", "", "x" * 161):
        with pytest.raises(ValidationError):
            tool.function_schema.validator.validate_python({"query": value})
    for field in ("scope", "conversation_id", "run_id"):
        with pytest.raises(ValidationError):
            tool.function_schema.validator.validate_python(
                {"query": "单价", field: "x"}
            )
