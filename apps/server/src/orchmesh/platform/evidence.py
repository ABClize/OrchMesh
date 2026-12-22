"""Read-only sources on the inherited Harness branch of an authorized root."""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

from pydantic_ai.messages import ModelResponse, ToolReturnPart
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentVersion,
    Artifact,
    Conversation,
    Operation,
    SandboxBinding,
    Skill,
    SkillInstallation,
    SkillPublication,
    SkillRevision,
    Task,
    TaskInput,
)
from . import delivery, history
from .artifacts import collected_outputs
from .mcp_grants import bound_connection, connections
from .operations import UNKNOWN_RECEIPT, identity

MAX_ENTRIES = 2_000
MAX_RECORD_CHARS = 4 * 1024 * 1024
type Heads = tuple[tuple[str, ...], bool]


@dataclass(frozen=True)
class Record:
    ref: str
    source: str
    text: str


@dataclass(frozen=True)
class Exchange:
    prompt: str
    answer: str
    records: list[Record] = field(default_factory=list)


@dataclass(frozen=True)
class Branch:
    exchanges: list[Exchange]
    partial: bool = False


@dataclass(frozen=True)
class _Source:
    conversation_id: str
    tools: list[str]
    skills: list[dict]
    grants: list[dict]
    mcps: list[dict]
    has_command: bool


def _chats(task: Task):
    return select(Conversation.id).where(
        Conversation.user_id == task.owner_id,
        Conversation.legacy.is_(False),
        Conversation.trial_revision.is_(None),
        Conversation.skill_trial["draft_id"].as_string().is_(None),
    )


def _eligible(task: Task) -> bool:
    return bool(
        task.inputs.start_after_entry
        and not task.legacy
        and task.parent_id is None
        and task.root_id == task.id
        and not task.trial
        and task.definition.get("skill_trial") is None
    )


async def heads(
    session: AsyncSession, task: Task, *, limit: int = MAX_ENTRIES
) -> Heads:
    """Freeze only scoped entry IDs, never results or permissions, for this turn."""
    if not _eligible(task):
        return (), False
    entries = await (await history.store(session)).load_entries(
        task.session_id, scope=str(task.owner_id), limit=limit
    )
    if not entries:
        return (), False
    found = []
    for entry in entries:
        if isinstance(entry.message, ModelResponse):
            found.append(entry.id)
            if entry.id == task.inputs.start_after_entry:
                return tuple(found), entries[0].parent_id is not None
    return (), False


async def _skills(session: AsyncSession, task: Task) -> set:
    """Check bound packages in bulk, never fetch source files or private drafts."""
    bindings = {
        (b["id"], b["revision"])
        for b in task.definition.get("skills", [])
        if b.get("kind") != "draft"
    }
    if not bindings:
        return set()
    pinned = (task.version.definition if task.version else {}).get("skills", [])
    installed = select(SkillInstallation.skill_id).where(
        SkillInstallation.owner_id == task.owner_id
    )
    published = (
        select(SkillPublication)
        .where(
            SkillPublication.skill_id == Skill.id,
            SkillPublication.revision == SkillRevision.id,
        )
        .exists()
    )
    available = await session.execute(
        select(Skill.id, SkillRevision.id)
        .join(SkillRevision, Skill.name == SkillRevision.definition["name"].as_string())
        .where(
            Skill.enabled.is_(True),
            Skill.id.in_([sid for sid, _ in bindings]),
            SkillRevision.id.in_([rev for _, rev in bindings]),
            (Skill.revision == SkillRevision.id) | published,
            Skill.builtin.is_(True)
            | Skill.id.in_(installed)
            | Skill.id.in_([b["id"] for b in pinned]),
        )
    )
    return bindings.intersection(available)


async def _commands(session, task, roots):
    """A command could have read *any* staged input, including late deliveries."""
    if "execution" not in task.definition.get("tools", []):
        return set()
    candidates = {
        tid
        for tid, row in roots.items()
        if row.has_command and "execution" in row.tools
    }
    if not candidates:
        return set()
    skills = await _skills(session, task)
    fixed = {g["id"]: g for g in task.inputs.execution_spec["grants"]}
    live = {}
    if fixed:
        files = await session.execute(
            select(Artifact.id, Artifact.name, Artifact.digest).where(
                Artifact.owner_id == task.owner_id, Artifact.id.in_(fixed.keys())
            )
        )
        live = {f.id: fixed[f.id] for f in files if fixed[f.id] == dict(f._mapping)}
    for tid in list(candidates):
        row = roots[tid]
        if not all(
            (b["id"], b["revision"]) in skills and b.get("kind") != "draft"
            for b in row.skills
        ) or not all(g == live.get(g["id"]) for g in row.grants):
            candidates.remove(tid)
    staged = await session.execute(
        select(SandboxBinding.task_id, SandboxBinding.evidence["inputs"]).where(
            SandboxBinding.task_id.in_(candidates)
        )
    )
    for tid, ids in staged:
        if not set(ids or ()).issubset(live):
            candidates.discard(tid)
    return candidates


@asynccontextmanager
async def _stream(result):
    try:
        yield result
    finally:
        await result.close()


async def _receipts(session, task, roots):
    live = await connections(session, task)
    commands = await _commands(session, task, roots)
    if not commands and not live:
        return
    query = (
        select(Operation)
        .where(
            Operation.task_id.in_(roots.keys()),
            Operation.receipt.is_not(None),
            ((Operation.tool == "run_command") & Operation.task_id.in_(commands))
            | Operation.tool.startswith("mcp__", autoescape=True),
        )
        .order_by(Operation.registered_at.desc(), Operation.operation_id.desc())
    )
    remaining = MAX_RECORD_CHARS
    async with _stream(
        await session.stream_scalars(query.execution_options(yield_per=8))
    ) as rows:
        async for op in rows:
            receipt = op.receipt
            if not receipt or op.acknowledged_at is not None:
                continue
            result = receipt.get("result")
            if isinstance(result, dict) and (
                "error" in result or result.get("kind") == UNKNOWN_RECEIPT
            ):
                continue
            if op.tool == "run_command":
                if not isinstance(result, dict) or result.get("exit_code") != 0:
                    continue
            elif not bound_connection(op.tool, roots[op.task_id].mcps, live):
                continue
            text = ToolReturnPart(op.tool, result).model_response_str()
            if not text:
                continue
            remaining -= len(text)
            if remaining < 0:
                yield None
                return
            ref = identity("operation", op.task_id, op.operation_id)[:24]
            yield op.task_id, op.registered_at, Record(ref, op.tool, text)


async def _reports(session, task, roots, directory):
    if "collaboration" not in task.definition.get("tools", []):
        return
    grants = {g["id"]: g for g in task.inputs.execution_spec.get("grants", [])}
    callers = [tid for tid, row in roots.items() if "collaboration" in row.tools]
    if not callers:
        return
    # The caller must be this exact prior root. A descendant may have delegated
    # or collected another result on the same tree without sharing it upwards.
    collected = await collected_outputs(session, task.owner_id, None, callers)
    query = (
        select(
            Task.root_id,
            Task.id,
            Task.conversation_id,
            Task.finished_at,
            TaskInput.execution_spec["agent_name"].as_string(),
            Task.resolution["summary"].as_string(),
            Task.resolution["delivery"],
        )
        .join(TaskInput, TaskInput.task_id == Task.id)
        .where(
            Task.root_id.in_(callers),
            Task.owner_id == task.owner_id,
            Task.outcome == "succeeded",
            Task.parent_id.is_not(None),
            Task.id.in_(collected),
        )
        .order_by(Task.finished_at.desc(), Task.id.desc())
    )
    remaining = MAX_RECORD_CHARS
    disk_budget = MAX_RECORD_CHARS
    files_left = 32
    async with _stream(
        await session.stream(query.execution_options(yield_per=8))
    ) as results:
        async for caller, target, cid, at, name, text, source in results:
            if cid != roots[caller].conversation_id or not text:
                continue
            label = f"子任务报告 · {name or 'Agent'}"
            if source:
                grant = grants.get(source["id"])
                if (
                    not directory
                    or not grant
                    or any(grant[k] != source[k] for k in ("name", "digest"))
                ):
                    continue
                if not files_left or not 0 <= source["size"] <= disk_budget:
                    yield None
                    continue
                files_left -= 1
                disk_budget -= source["size"]
                try:
                    text = await delivery.original(
                        session, directory, task.owner_id, target, cid, source
                    )
                except ValueError:
                    continue
                if not text:
                    continue
                label += f" · 原件 {source['name']}"
            remaining -= len(text)
            if remaining < 0:
                yield None
                return
            ref = identity("report", caller, target)[:24]
            yield caller, at, Record(ref, label, text)


async def load(
    session: AsyncSession,
    task: Task,
    *,
    limit: int = MAX_ENTRIES,
    frozen: Heads | None = None,
    directory: Path | None = None,
) -> Branch:
    """Caller holds the current Claim. Only a same-turn snapshot may supply frozen."""
    keys, partial = (
        frozen if frozen is not None else await heads(session, task, limit=limit)
    )
    if not keys or not _eligible(task) or keys[-1] != task.inputs.start_after_entry:
        return Branch([])
    chats = _chats(task)
    if not await session.scalar(chats.where(Conversation.id == task.conversation_id)):
        return Branch([])
    spec = TaskInput.execution_spec
    agent = spec["agent_id"].as_string()
    head = Task.resolution["head"].as_string()
    rows = await session.execute(
        select(
            Task.id,
            Task.conversation_id,
            head.label("head"),
            TaskInput.request_body["prompt"].as_string().label("prompt"),
            Task.resolution["summary"].as_string().label("answer"),
            spec["mcps"].label("mcps"),
            spec["grants"].label("grants"),
            spec["definition"]["tools"].label("tools"),
            spec["definition"]["skills"].label("skills"),
            select(Operation.task_id)
            .where(
                Operation.task_id == Task.id,
                Operation.tool == "run_command",
                Operation.receipt.is_not(None),
            )
            .exists()
            .label("has_command"),
            AgentVersion.definition["tools"].label("version_tools"),
            AgentVersion.definition["skills"].label("version_skills"),
            agent.label("agent"),
        )
        .join(TaskInput, TaskInput.task_id == Task.id)
        .outerjoin(AgentVersion, AgentVersion.id == Task.version_id)
        .where(
            Task.owner_id == task.owner_id,
            Task.parent_id.is_(None),
            Task.outcome == "succeeded",
            Task.conversation_id.in_(chats),
            head.in_(keys),
            spec["trial"].as_boolean().is_not(True),
            spec["legacy"].as_boolean().is_not(True),
            spec["definition"]["skill_trial"].as_string().is_(None),
        )
    )
    by_head = {
        row.head: row
        for row in rows
        if isinstance(row.prompt, str) and isinstance(row.answer, str)
    }
    exchanges = {}
    sources = {}
    for key in keys:
        if row := by_head.get(key):
            exchanges[row.id] = Exchange(row.prompt, row.answer)
            if row.agent == task.agent_id:
                sources[row.id] = _Source(
                    row.conversation_id,
                    (row.version_tools if row.tools is None else row.tools) or [],
                    (row.version_skills if row.skills is None else row.skills) or [],
                    row.grants or [],
                    row.mcps or [],
                    row.has_command,
                )
    if sources:
        ordered = []
        for stream in (
            _reports(session, task, sources, directory),
            _receipts(session, task, sources),
        ):
            async for item in stream:
                if item is None:
                    partial = True
                else:
                    ordered.append(item)
        for tid, _, record in sorted(ordered, key=lambda item: item[1]):
            exchanges[tid].records.append(record)
    return Branch(list(exchanges.values()), partial)
