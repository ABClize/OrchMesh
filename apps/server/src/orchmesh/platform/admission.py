"""Freeze one authorized task and enqueue it in the same PostgreSQL transaction."""

import copy
import hashlib
import uuid

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..prompt_settings import read_prompts
from ..storage import (
    AgentDefinition,
    AgentVersion,
    Artifact,
    Conversation,
    McpServer,
    SkillDraft,
    SkillRevision,
    Task,
    TaskInput,
    User,
)
from .artifacts import collected_outputs
from .capabilities import authorize_invocation, request_identity, select_capabilities
from .catalog import freeze_definition
from .dispatch import Dispatch
from .mcp import bound_servers
from .skills import default_assistant_skills, freeze_skills
from .web_tools import search_route


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prompt: str = Field(min_length=1, max_length=32000)
    quote: str | None = None
    skills: list[dict] = Field(default_factory=list)
    agent_id: str | None = None
    # Only explicitly granted inputs may cross a delegation.
    input_ids: list[str] = Field(default_factory=list)
    version_id: str | None = None


class ExecutionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    agent_id: str | None
    agent_name: str
    definition: dict
    model: dict
    platform_prompt: str
    run_timeout: int
    max_tasks_per_root: int
    task_request_limit: int
    search: dict | None
    grants: list[dict]
    mcps: list[dict]
    checkpoint: str | None
    source_session: str | None


async def owned_conversation(
    session: AsyncSession, owner: uuid.UUID, conversation_id: str
) -> Conversation:
    item = await session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == owner)
        .with_for_update()
    )
    if item is None:
        raise HTTPException(404, "Conversation not found")
    if item.archived or item.legacy:
        raise HTTPException(409, "Conversation is read-only")
    return item


def check_identity(existing: Task, cid: str, request: Submission) -> None:
    if (
        existing.conversation_id != cid
        or existing.inputs.request_body != request.model_dump(mode="json")
    ):
        raise HTTPException(409, "请求编号已被不同的输入使用")


async def default_definition(session, user, conversation, text):
    result = {
        "name": "OrchMesh",
        "instructions": text,
        "tools": ["collaboration", "web", "execution"],
    }
    if binding := conversation.skill_trial:
        draft = await session.get(SkillDraft, binding["draft_id"])
        rev = await session.get(SkillRevision, binding["revision"])
        if not draft or draft.owner_id != user.id or draft.deleted_at or not rev:
            raise HTTPException(404, "Private skill trial unavailable")
        result["skills"] = [
            {
                "id": draft.id,
                "revision": rev.id,
                "name": rev.definition["name"],
                "description": rev.definition["description"],
                "kind": "draft",
            }
        ]
        result["skill_trial"] = binding
    else:
        result["skills"] = await default_assistant_skills(session, user.id)
        result["skill_authoring"] = True
        result["agent_authoring"] = True
    return result


async def select_agent(session, user, selected: str, requested_version: str | None):
    trial = selected.startswith("draft:")
    identifier = selected.removeprefix("draft:")
    agent = await session.get(
        AgentDefinition, identifier, with_for_update={"read": True}
    )
    if not agent or agent.archived or (trial and agent.owner_id != user.id):
        raise HTTPException(404, "Agent not found")
    if trial:
        version = AgentVersion(
            id=str(uuid.uuid4()),
            agent_id=agent.id,
            definition=await freeze_definition(session, agent),
        )
        session.add(version)
    else:
        if not agent.published_version:
            raise HTTPException(404, "Published agent not found")
        if requested_version and requested_version != agent.published_version:
            raise HTTPException(409, "智能体已更新，请重新确认版本")
        version = await session.get(AgentVersion, agent.published_version)
        if not version or version.agent_id != identifier:
            raise HTTPException(409, "智能体版本不可用")
        await freeze_skills(session, version.definition.get("skills", []))
    return agent, version


def connection_grant(item: McpServer) -> dict:
    # Credentials and an on-demand catalog can change independently.
    return {
        "id": item.id,
        "name": item.name,
        "revision": hashlib.sha256(item.encrypted_config.encode()).hexdigest(),
        "catalog_revision": (item.last_probe or {}).get("catalog_revision"),
    }


async def file_grants(session, conversation, parent, ids):
    inherited = (conversation.session_fork or {}).get("input_ids", [])
    query = select(Artifact).where(Artifact.owner_id == conversation.user_id)
    if parent:
        if not ids:
            return []
        previous = [x["id"] for x in parent.inputs.execution_spec["grants"]]
        delivered = collected_outputs(
            conversation.user_id, conversation.id, [parent.id]
        )
        query = query.where(
            Artifact.id.in_(ids),
            or_(
                Artifact.id.in_(previous),
                (Artifact.conversation_id == conversation.id)
                & Artifact.task_id.in_(delivered),
            ),
        )
    else:
        # Other branches and subagents' scratch files are never shared implicitly.
        roots = select(Task.id).where(
            Task.owner_id == conversation.user_id,
            Task.parent_id.is_(None),
            Task.conversation_id == conversation.id,
            Task.outcome == "succeeded",
        )
        delivered = collected_outputs(conversation.user_id, conversation.id, roots)
        query = query.where(
            or_(
                (Artifact.conversation_id == conversation.id)
                & or_(
                    Artifact.task_id == "input",
                    Artifact.task_id.in_(roots),
                    Artifact.task_id.in_(delivered),
                ),
                Artifact.id.in_(inherited),
            )
        )
    rows = list(await session.scalars(query.order_by(Artifact.id)))
    if parent and len(rows) != len(ids):
        raise HTTPException(404, "Input unavailable")
    return [{"id": row.id, "name": row.name, "digest": row.digest} for row in rows]


async def create_task(
    session: AsyncSession,
    settings: Settings,
    dispatch: Dispatch,
    conversation: Conversation,
    request: Submission,
    key: str,
    *,
    parent: Task | None = None,
    previous: Task | None = None,
    retry_of: str | None = None,
) -> Task:
    owner = conversation.user_id
    user = await session.get(User, owner)
    if not user or not user.is_active:
        raise HTTPException(403, "Account unavailable")
    prompts = read_prompts(settings)
    selected = request.agent_id
    base: dict = {}
    version_id = "assistant-v1"
    try:
        if selected:
            agent, version = await select_agent(
                session, user, selected, request.version_id
            )
            version_id, base = version.id, version.definition
            effective = copy.deepcopy(base)
            servers = await bound_servers(session, agent.owner_id, base.get("mcps", []))
        else:
            effective = await default_definition(
                session, user, conversation, prompts.assistant
            )
            servers = await session.scalars(
                select(McpServer)
                .where(McpServer.owner_id == owner, McpServer.enabled.is_(True))
                .order_by(McpServer.name)
            )
        if not parent:
            await select_capabilities(
                session,
                owner,
                request.prompt,
                effective,
                request.skills,
                pinned=bool(selected or conversation.skill_trial),
            )
            profile = settings.resolve_model(conversation.model_id)
            if (
                conversation.reasoning != "default"
                and conversation.reasoning not in profile.effort_ids
            ):
                raise ValueError("Selected reasoning level is no longer supported")
            model = profile.snapshot(conversation.reasoning)
        else:
            model = parent.model
        await authorize_invocation(
            session, effective, request.prompt if not parent else None
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from None

    tid = str(uuid.uuid4())
    # A Task writes to a private Harness branch. Cancelling a deferred turn
    # cannot leave unpaired tool calls on the next root's model history.
    session_key = str(uuid.uuid4())
    prior = (
        (previous.resolution or {}) if previous else (conversation.session_fork or {})
    )
    # A child has its own independent model history and empty file baseline.
    if parent:
        prior = {}
    spec = ExecutionSpec(
        agent_id=selected,
        agent_name=effective["name"],
        definition={k: v for k, v in effective.items() if base.get(k) != v},
        model=model,
        platform_prompt=prompts.platform,
        run_timeout=settings.run_timeout,
        max_tasks_per_root=parent.inputs.execution_spec["max_tasks_per_root"]
        if parent
        else settings.max_tasks_per_root,
        task_request_limit=settings.task_request_limit,
        search=search_route(settings) if "web" in effective.get("tools", []) else None,
        grants=await file_grants(session, conversation, parent, request.input_ids),
        mcps=[connection_grant(s) for s in servers],
        checkpoint=prior.get("checkpoint"),
        source_session=prior.get("source_session"),
    )
    task = Task(
        id=tid,
        owner_id=owner,
        conversation_id=conversation.id,
        request_key=key,
        parent_id=parent.id if parent else None,
        root_id=parent.root_id if parent else tid,
        version_id=version_id,
        inputs=TaskInput(
            request_body=request.model_dump(mode="json"),
            execution_spec=spec.model_dump(mode="json"),
            session_key=session_key,
            start_after_entry=prior.get("head"),
            retry_of=retry_of,
        ),
    )
    if not previous and not parent and conversation.title == "新对话":
        title = " ".join(request.prompt.split())
        conversation.title = title if len(title) <= 40 else title[:39] + "…"
    session.add(task)
    await dispatch.enqueue(session, "execute_task", tid, tid)
    return task


async def admit_root(
    service, owner, cid, prompt, request_id, *, skills=None, quote=None, agent_id=None
) -> str:
    if not request_id.strip() or len(request_id) > 128 or not prompt.strip():
        raise HTTPException(422, "消息和请求编号不能为空")
    async with service.settings._model_lock, service.db.sessions.begin() as session:
        conv = await owned_conversation(session, owner, cid)
        request = Submission(
            agent_id=agent_id or conv.agent_id,
            prompt=prompt,
            quote=quote,
            skills=request_identity(skills or [])["skills"],
        )
        existing = await session.scalar(
            select(Task).where(
                Task.owner_id == owner,
                Task.parent_id.is_(None),
                Task.request_key == request_id,
            )
        )
        if existing:
            check_identity(existing, cid, request)
            return existing.id
        previous = await session.scalar(
            select(Task)
            .where(
                Task.conversation_id == cid,
                Task.owner_id == owner,
                Task.parent_id.is_(None),
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
            .limit(1)
        )
        if previous and not previous.outcome:
            raise HTTPException(409, "A task is already active in this conversation")
        return (
            await create_task(
                session,
                service.settings,
                service,
                conv,
                request,
                request_id,
                previous=previous,
            )
        ).id
