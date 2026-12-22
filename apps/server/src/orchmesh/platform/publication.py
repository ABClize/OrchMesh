"""One editable record, one immutable snapshot per candidate, ordinary trial Tasks."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_ai.messages import ToolReturnPart
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import (
    AgentDefinition,
    AgentVersion,
    Conversation,
    Knowledge,
    Task,
    TaskInput,
)
from .mcp import FrozenMcpBinding, McpBinding, freeze_agent_mcps
from .skills import freeze_skills

AgentName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
AgentDescription = Annotated[str, Field(max_length=2000)]
AgentInstructions = Annotated[str, Field(min_length=1, max_length=32000, pattern=r"\S")]
Capability = Literal["collaboration", "execution", "web"]
Revision = Annotated[int, Field(strict=True, ge=1)]
MAX_BINDINGS = 50


class SkillBinding(BaseModel, extra="forbid", strict=True):
    id: str
    revision: str


class FrozenSkill(SkillBinding):
    name: str
    description: str


class Document(BaseModel, extra="forbid"):
    title: str
    content: str


class AgentContent(BaseModel, extra="forbid", strict=True):
    name: AgentName
    shareable: bool = False
    description: AgentDescription = ""
    instructions: AgentInstructions
    tools: list[Capability] = Field(default_factory=list)
    knowledge_ids: list[str] = Field(default_factory=list, max_length=MAX_BINDINGS)

    @field_validator("tools")
    @classmethod
    def canonical_tools(cls, values: list[Capability]) -> list[Capability]:
        order: tuple[Capability, ...] = ("collaboration", "execution", "web")
        return [tool for tool in order if tool in values]

    @field_validator("knowledge_ids")
    @classmethod
    def unique(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(values))


class AgentDraftInput(AgentContent):
    skills: list[SkillBinding] = Field(default_factory=list, max_length=MAX_BINDINGS)
    mcps: list[McpBinding] = Field(default_factory=list, max_length=MAX_BINDINGS)


class FrozenAgentDefinition(AgentContent):
    skills: list[FrozenSkill]
    mcps: list[FrozenMcpBinding]
    knowledge: list[Document]


class EditDraft(AgentDraftInput):
    expected_revision: Revision


class RevisionCheck(BaseModel, extra="forbid"):
    expected_revision: Revision


class Publication(RevisionCheck):
    trial_task_id: str = Field(min_length=1, max_length=64)


def check_revision(agent: AgentDefinition, expected: int | None) -> None:
    if expected != agent.revision:
        raise HTTPException(409, "草稿、试运行或发布状态已更新，请刷新后再操作。")


async def freeze_definition(
    session: AsyncSession, agent: AgentDefinition, *, lock: bool = True
) -> dict:
    draft = AgentDraftInput.model_validate(agent.draft).model_dump()
    draft["mcps"] = await freeze_agent_mcps(
        session, agent.owner_id, draft["mcps"], lock=lock
    )
    try:
        draft["skills"] = await freeze_skills(session, draft["skills"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    ids = draft["knowledge_ids"]
    documents = {}
    if ids:
        query = (
            select(Knowledge)
            .where(Knowledge.owner_id == agent.owner_id, Knowledge.id.in_(ids))
            .order_by(Knowledge.id)
            .execution_options(populate_existing=True)
        )
        rows = await session.scalars(
            query.with_for_update(read=True) if lock else query
        )
        documents = {
            row.id: {"title": row.title, "content": row.content} for row in rows
        }
        if len(documents) != len(ids):
            raise HTTPException(422, "只能添加此智能体所属用户的知识。")
    draft["knowledge"] = [documents[key] for key in ids]
    return FrozenAgentDefinition.model_validate(draft).model_dump()


async def save_draft(
    session: AsyncSession,
    owner: uuid.UUID,
    draft: AgentDraftInput,
    agent: AgentDefinition | None = None,
    expected_revision: int | None = None,
) -> AgentDefinition:
    """HTTP and the author's tool share validation, revision and invalidation."""
    data = draft.model_dump(exclude={"expected_revision"})
    if agent is None:
        if expected_revision is not None:
            raise HTTPException(422, "创建草稿时请省略修订号。")
        agent = AgentDefinition(owner_id=owner, draft=data)
        session.add(agent)
    else:
        check_revision(agent, expected_revision)
        if data != agent.draft:
            agent.draft = data
            agent.candidate_version = None
            agent.revision += 1
    await freeze_definition(session, agent)
    await session.flush()
    return agent


async def active_agent(
    session: AsyncSession,
    identifier: str,
    *,
    trial_owner: uuid.UUID | None = None,
    write: bool = False,
) -> AgentDefinition:
    query = select(AgentDefinition).where(
        AgentDefinition.id == identifier, AgentDefinition.archived.is_(False)
    )
    if trial_owner is not None:
        query = query.where(AgentDefinition.owner_id == trial_owner)
    else:
        query = query.where(AgentDefinition.published_version.is_not(None))
    agent = await session.scalar(
        query.with_for_update(read=not write).execution_options(populate_existing=True)
    )
    if agent is None:
        raise HTTPException(404, "智能体不存在或已下架。")
    return agent


async def live_version(
    session: AsyncSession, agent: AgentDefinition, expected: str | None
) -> AgentVersion:
    if expected != agent.published_version:
        raise HTTPException(409, "智能体已更新，请重新确认版本或新建空白对话。")
    version = await session.get(AgentVersion, agent.published_version)
    if not version or version.agent_id != agent.id:
        raise HTTPException(409, "智能体版本不可用。")
    return version


async def trial_version(
    session: AsyncSession, agent: AgentDefinition, chat: Conversation
) -> AgentVersion:
    """The caller holds both row locks until enqueue commits."""
    check_revision(agent, chat.trial_revision)
    frozen = await freeze_definition(session, agent)
    version = (
        await session.get(AgentVersion, agent.candidate_version)
        if agent.candidate_version
        else None
    )
    if (
        not version
        or version.agent_id != agent.id
        or version.definition != frozen
        or version.published_at
    ):
        if chat.agent_version:
            raise HTTPException(409, "试运行依赖已改变，请重新试运行。")
        version = AgentVersion(
            id=str(uuid.uuid4()), agent_id=agent.id, definition=frozen
        )
        session.add(version)
        agent.candidate_version = version.id
        agent.revision += 1
        chat.trial_revision = agent.revision
    if chat.agent_version and chat.agent_version != version.id:
        raise HTTPException(409, "候选版本已更新，请重新试运行。")
    chat.agent_version = version.id
    return version


def successful_trials(agent: AgentDefinition):
    spec = TaskInput.execution_spec
    return (
        select(Task)
        .join(TaskInput, Task.id == TaskInput.task_id)
        .where(
            Task.owner_id == agent.owner_id,
            Task.parent_id.is_(None),
            Task.outcome == "succeeded",
            Task.version_id == agent.candidate_version,
            spec["agent_id"].as_string() == agent.id,
            spec["trial"].as_boolean().is_(True),
        )
    )


async def trial_previews(session: AsyncSession, agent: AgentDefinition) -> list[dict]:
    from .transcript import entries, successful_return

    if not agent.candidate_version:
        return []
    rows = await session.scalars(
        successful_trials(agent)
        .order_by(Task.created_at.desc(), Task.id.desc())
        .limit(12)
    )
    result = []
    for task in rows:
        tools: set[str] = set()
        failed: set[str] = set()
        for entry in await entries(session, task):
            for part in entry.message.parts:
                if isinstance(part, ToolReturnPart):
                    target = tools if successful_return(part) else failed
                    target.add(part.tool_name)
        result.append(
            {
                "id": task.id,
                "conversation_id": task.conversation_id,
                "prompt": task.prompt[:500],
                "result": ((task.resolution or {}).get("summary") or "")[:1000],
                "tools": sorted(tools),
                "failed_tools": sorted(failed),
                "model": task.model.get("id", ""),
            }
        )
    return result


async def publish_candidate(
    session: AsyncSession, agent: AgentDefinition, body: Publication
) -> None:
    """Promote exactly one tested candidate under the locked author row."""
    if agent.published_version and agent.revision == body.expected_revision + 1:
        online = await session.get(AgentVersion, agent.published_version)
        if (
            online
            and online.agent_id == agent.id
            and online.accepted_trial_task_id == body.trial_task_id
        ):
            return
    check_revision(agent, body.expected_revision)
    if not agent.candidate_version:
        raise HTTPException(409, "请先完成一次当前草稿的试运行，再发布。")
    trial = await session.scalar(
        successful_trials(agent).where(Task.id == body.trial_task_id)
    )
    if (
        not trial
        or not trial.version
        or trial.version.agent_id != agent.id
        or trial.version.published_at
    ):
        raise HTTPException(409, "请选择当前候选版本的一次成功试运行。")
    try:
        frozen = await freeze_definition(session, agent)
    except (HTTPException, ValidationError) as exc:
        raise HTTPException(409, "绑定资源已不可用，请检查草稿并重新试运行。") from exc
    if frozen != trial.version.definition:
        raise HTTPException(409, "绑定资源已变化，请重新试运行。")
    trial.version.accepted_trial_task_id = trial.id
    trial.version.published_at = datetime.now(UTC)
    agent.published_version = trial.version.id
    agent.candidate_version = None
    agent.revision += 1
