"""Scoped reads using the real Harness store, SQL task rows and receipt types."""

from contextlib import aclosing
from datetime import timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from conftest import authenticated
from pydantic_ai import Conversation
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai_harness.conversation_store import SqliteConversationStore
from scenarios import admit, configure, start, task_row
from sqlalchemy import select

from orchmesh.platform import evidence, history
from orchmesh.platform.coordination import authorized
from orchmesh.platform.mcp_grants import connection_grant
from orchmesh.platform.operations import UNKNOWN_RECEIPT, local_receipt
from orchmesh.storage import (
    AgentDefinition,
    AgentVersion,
    Artifact,
    Delegation,
    McpServer,
    SandboxBinding,
    Skill,
    SkillRevision,
    Task,
    now_utc,
)
from orchmesh.storage import Conversation as Chat

MCP = "mcp__logistics__manifest"
TOOLS = ["execution", "collaboration"]
SKILL = {"id": "test", "revision": "v1", "name": "logistics"}
FILE = {"id": "upload", "name": "a.txt", "digest": "correct"}


def _bind(task, connection):
    task.inputs.execution_spec = {
        **task.inputs.execution_spec,
        "mcps": [{**connection_grant(connection), "tool_loading": "on-demand"}],
        "grants": [FILE],
        "definition": {"tools": TOOLS, "skills": [SKILL]},
    }


def _receipt(task, key, name, result):
    op = local_receipt(task, key, name, {}, {})
    op.receipt = {"result": result}
    return op


def _delegate(caller, target, *, collected=True):
    return Delegation(
        caller_id=caller,
        target_id=target,
        turn_id="epoch",
        call_id=str(uuid4()),
        reused=True,
        collected_at=now_utc() if collected else None,
    )


@pytest.fixture
async def example(app, tmp_path, monkeypatch):
    manager = configure(app)
    store = SqliteConversationStore(database=tmp_path / "evidence.sqlite")
    monkeypatch.setattr(history, "store", AsyncMock(return_value=store))
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(manager, client)
    claim = await start(manager, tid)
    root = task_row(owner, cid, tid="root", prompt="原始要求", summary="上次答复")
    server = McpServer(
        id="remote",
        owner_id=owner,
        name="logistics",
        enabled=True,
        encrypted_config="opaque",
        last_probe={"catalog_revision": "tested", "tools": [{"name": MCP}]},
    )
    _bind(root, server)
    entries = await store.save(
        Conversation(
            conversation_id=root.session_id,
            messages=[
                ModelRequest.user_text_prompt("引用内容", instructions="隐藏指令"),
                ModelResponse([ToolCallPart(MCP, {"token": "秘密凭证"}, "call")]),
                ModelRequest([ToolReturnPart(MCP, "非正式记录", "call")]),
                ModelResponse([TextPart("上次答复")]),
            ],
        ),
        scope=str(owner),
    )
    assert root.resolution is not None
    root.resolution.update(head=entries[-1].id, source_session=root.session_id)
    child = task_row(
        owner,
        cid,
        tid="report",
        parent=root.id,
        root=root.id,
        name="盘点员",
        prompt="私人委派",
        summary="正式报告" * 700,
    )
    async with manager.db.sessions.begin() as session:
        current = await authorized(session, claim)
        _bind(current, server)
        await store.fork(
            root.session_id,
            source_scope=str(owner),
            scope=str(owner),
            new_conversation_id=current.session_id,
        )
        current.inputs.start_after_entry = entries[-1].id
        session.add_all(
            [
                root,
                child,
                server,
                _delegate(root.id, child.id),
                _delegate(root.id, child.id),
                Skill(
                    **SKILL, builtin=True, enabled=True, description="", source="local"
                ),
                SkillRevision(id="v1", definition={"name": "logistics"}, files={}),
                Artifact(
                    **FILE,
                    path="private/path",
                    size=7,
                    owner_id=owner,
                    conversation_id=cid,
                    task_id="input",
                ),
                SandboxBinding(
                    task_id=root.id,
                    generation=1,
                    creation_key="sandbox",
                    evidence={"inputs": ["upload"]},
                    released_at=now_utc(),
                ),
                _receipt(root, "mcp", MCP, "原始凭证"),
                local_receipt(
                    root,
                    "command",
                    "run_command",
                    {"command": "echo hidden"},
                    {"exit_code": 0, "stdout": "工作区合计", "stderr": ""},
                ),
                _receipt(child, "private", MCP, "子任务私有回执"),
            ]
        )
    return manager.db.sessions, claim


async def _branch(example, **options):
    sessions, claim = example
    async with sessions.begin() as session:
        current = await authorized(session, claim)
        return await evidence.load(session, current, **options)


async def test_report_answer_is_searchable_without_inventing_a_user_request(example):
    from orchmesh.platform import relevance

    sessions, _ = example
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        root.is_report = True
        root.inputs.request_body = {"prompt": "后台任务回报", "report_sources": ["job"]}
        root.resolution = {**root.resolution, "summary": "核算结果 95 元"}
    branch = await _branch(example)
    assert not relevance.select(branch, "请查之前我说的后台任务回报", set())
    found = relevance.select(branch, "之前的核算结果 95 元", set())
    assert [hit["来源"] for hit in found] == ["助手答复"]
    assert not branch.exchanges[0].records


async def test_uses_only_published_receipts_and_collected_summaries(example):
    sessions, claim = example
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        for name in ("read", "remember_preference", "present", "save_agent_draft"):
            session.add(_receipt(root, name, name, "私人资料"))
        for key, result in (
            ("failure", {"error": "MCP_ERROR"}),
            ("unknown", {"kind": UNKNOWN_RECEIPT, "unknown": True}),
        ):
            session.add(local_receipt(root, key, MCP, {}, result))
        session.add(
            local_receipt(
                root,
                "bad",
                "run_command",
                {"command": "invalid"},
                {"exit_code": 1, "stderr": "private"},
            )
        )
        pending = local_receipt(root, "pending", MCP, {}, {})
        pending.receipt = None
        session.add(pending)
        session.add(_receipt(root, "other", "mcp__other__query", "其他连接"))
        current = await authorized(session, claim)
        frozen = await evidence.heads(session, current)
    branch = await _branch(example)
    assert branch == await _branch(example, frozen=frozen)
    assert not branch.partial
    (only,) = branch.exchanges
    assert (only.prompt, only.answer) == ("原始要求", "上次答复")
    assert len(only.records) == 3
    assert len({r.ref for r in only.records}) == 3
    for r in only.records:
        assert len(r.ref) == 24 and int(r.ref, 16)
    values = {r.source: r.text for r in only.records}
    assert values[MCP] == "原始凭证"
    assert values["子任务报告 · 盘点员"] == "正式报告" * 700
    assert "工作区合计" in values["run_command"]
    assert "隐藏" not in str(branch) and "私人" not in str(branch)
    assert await _branch(example, limit=1) == evidence.Branch([only], True)
    assert not (await _branch(example, frozen=(("wrong-anchor",), False))).exchanges


@pytest.mark.parametrize(
    "field",
    [
        "enabled",
        "encrypted_config",
        "last_probe",
        "owner_id",
        "removed",
        "source",
        "current",
    ],
)
async def test_connection_revocation_rechecked_after_freezing(example, field):
    sessions, claim = example
    async with sessions.begin() as session:
        task = await authorized(session, claim)
        frozen = await evidence.heads(session, task)
        server = await session.get(McpServer, "remote")
        if field == "removed":
            await session.delete(server)
        elif field in ("source", "current"):
            edited = task if field == "current" else await session.get(Task, "root")
            edited.inputs.execution_spec = {**edited.inputs.execution_spec, "mcps": []}
        else:
            setattr(
                server,
                field,
                {
                    "enabled": False,
                    "encrypted_config": "rotated",
                    "last_probe": {"catalog_revision": "new"},
                    "owner_id": uuid4(),
                }[field],
            )
    branch = await _branch(example, frozen=frozen)
    assert "原始凭证" not in str(branch)
    assert "工作区合计" in str(branch)


@pytest.mark.parametrize(
    "field",
    ["execution", "input", "digest", "staged", "skill", "permission", "package"],
)
async def test_command_requires_all_original_resources(example, field):
    sessions, claim = example
    async with sessions.begin() as session:
        task = await authorized(session, claim)
        if field == "execution":
            root = await session.get(Task, "root")
            root.inputs.execution_spec = {
                **root.inputs.execution_spec,
                "definition": {"tools": []},
            }
        elif field == "input":
            task.inputs.execution_spec = {**task.inputs.execution_spec, "grants": []}
        elif field == "digest":
            (await session.get(Artifact, "upload")).digest = "different"
        elif field == "staged":
            binding = await session.get(SandboxBinding, ("root", 1))
            binding.evidence = {"inputs": ["upload", "ungranted_child_file"]}
        elif field == "skill":
            (await session.get(Skill, "test")).enabled = False
        elif field == "permission":
            task.inputs.execution_spec = {
                **task.inputs.execution_spec,
                "definition": {"tools": []},
            }
        elif field == "package":
            task.inputs.execution_spec = {
                **task.inputs.execution_spec,
                "definition": {"tools": TOOLS, "skills": []},
            }
    branch = await _branch(example)
    assert "工作区合计" not in str(branch)
    assert "原始凭证" in str(branch)


async def test_recall_rechecks_borrowed_report_after_withdrawal(example):
    sessions, claim = example
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        shared = task_row(
            root.owner_id,
            root.conversation_id,
            root=root.id,
            parent="report",
            agent="shared",
            version="shared-v1",
            summary="跨分支报告",
        )
        shared.inputs.request_body.update(share_as="核对", input_ids=[])
        session.add_all(
            [
                AgentDefinition(
                    id="shared",
                    owner_id=root.owner_id,
                    draft={"name": "审阅"},
                    published_version="shared-v1",
                ),
                AgentVersion(
                    id="shared-v1", agent_id="shared", definition={"shareable": True}
                ),
                shared,
                _delegate(root.id, shared.id),
            ]
        )
        frozen = await evidence.heads(session, await authorized(session, claim))
    assert "跨分支报告" in str(await _branch(example, frozen=frozen))
    async with sessions.begin() as session:
        (await session.get(AgentDefinition, "shared")).archived = True
    branch = await _branch(example, frozen=frozen)
    assert "跨分支报告" not in str(branch)
    assert "正式报告" in str(branch)


async def test_never_infer_delegation_or_cross_branches(example):
    sessions, claim = example
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        for kind in (
            "other-owner",
            "other-chat",
            "other-root",
            "failed",
            "uncollected",
            "grandchild",
        ):
            target = task_row(
                uuid4() if kind == "other-owner" else root.owner_id,
                "other" if kind == "other-chat" else root.conversation_id,
                root="other" if kind == "other-root" else root.id,
                parent=root.id,
                outcome="failed" if kind == "failed" else "succeeded",
                summary="未授权",
            )
            session.add_all(
                [
                    target,
                    _delegate(
                        "report" if kind == "grandchild" else root.id,
                        target.id,
                        collected=kind != "uncollected",
                    ),
                ]
            )
        other = task_row(root.owner_id, root.conversation_id, summary="未授权")
        assert other.resolution is not None
        other.resolution.update(head="other-branch")
        session.add(other)
    assert "未授权" not in str(await _branch(example))
    async with sessions.begin() as session:
        for assignment in await session.scalars(select(Delegation)):
            assignment.collected_at = None
    assert "正式报告" not in str(await _branch(example))


async def test_scoped_to_live_conversation_after_snapshot(example):
    sessions, claim = example
    async with sessions.begin() as session:
        task = await authorized(session, claim)
        frozen = await evidence.heads(session, task)
        chat = await session.get(Chat, claim.conversation_id)
        chat.trial_revision = 1
    assert not (await _branch(example, frozen=frozen)).exchanges


async def test_keep_most_recent_whole_receipt_on_overflow(example, monkeypatch):
    sessions, _ = example
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        newest = _receipt(root, "latest", MCP, "最新凭证")
        newest.registered_at = now_utc() + timedelta(seconds=1)
        session.add(newest)
    monkeypatch.setattr(evidence, "MAX_RECORD_CHARS", 4)
    branch = await _branch(example)
    assert branch.partial
    assert [r.text for r in branch.exchanges[0].records] == ["最新凭证"]


async def test_binding_requires_one_exact_connection_and_catalog_tool(example):
    from orchmesh.platform.remote_tools import public_name
    from orchmesh.storage import Operation

    sessions, claim = example
    prefix = "m" * 32
    public = public_name(prefix, "report__" * 15)
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        current = await authorized(session, claim)
        server = await session.get(McpServer, "remote")
        server.name = prefix
        server.last_probe = {"catalog_revision": "long", "tools": [{"name": public}]}
        for task in [root, current]:
            _bind(task, server)
        saved = await session.get(Operation, ("root", "mcp"))
        saved.tool = public
        session.add(_receipt(root, "other", public_name(prefix, "hidden"), "隐藏工具"))
    branch = await _branch(example)
    assert "原始凭证" in str(branch) and "隐藏工具" not in str(branch)
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        spec = root.inputs.execution_spec
        origin = spec["mcps"][0]
        root.inputs.execution_spec = {**spec, "mcps": [{**origin, "id": "replaced"}]}
    assert "原始凭证" not in str(await _branch(example))
    async with sessions.begin() as session:
        root = await session.get(Task, "root")
        root.inputs.execution_spec = {
            **spec,
            "mcps": [origin, {**origin, "id": "ambiguous"}],
        }
    assert "原始凭证" not in str(await _branch(example))


async def test_issued_original_requires_a_live_frozen_file_grant(
    example, tmp_path, monkeypatch
):
    from orchmesh.platform import artifacts

    sessions, claim = example
    item = await artifacts.store(
        tmp_path, "report", "op", 0, "ledger.txt", b"delivered row 91"
    )
    grant = {k: item[k] for k in ("id", "name", "digest")}
    async with sessions.begin() as session:
        task = await authorized(session, claim)
        frozen = await evidence.heads(session, task)
        report = await session.get(Task, "report")
        report.inputs.request_body = {
            **report.inputs.request_body,
            "delivery": "original",
        }
        artifacts.publish_item(session, tmp_path, report, item)
        report.resolution = {
            **report.resolution,
            "delivery": {**grant, "kind": "mcp", "size": item["size"]},
        }

    async def read():
        return await _branch(example, frozen=frozen, directory=tmp_path)

    assert "delivered row 91" not in str(await read())
    async with sessions.begin() as session:
        task = await authorized(session, claim)
        spec = task.inputs.execution_spec
        task.inputs.execution_spec = {**spec, "grants": [*spec["grants"], grant]}
    assert "delivered row 91" in str(await read())
    with monkeypatch.context() as patch:
        patch.setattr(evidence, "MAX_RECORD_CHARS", 5)
        patch.setattr(
            artifacts, "verified_bytes", AsyncMock(side_effect=AssertionError)
        )
        partial = await read()
        assert partial.partial and "delivered row 91" not in str(partial)
    async with sessions.begin() as session:
        row = await session.get(Artifact, item["id"])
        row.digest = "changed"
    assert "delivered row 91" not in str(await read())
