"""Freeze one authorized task and enqueue it in the same PostgreSQL transaction."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import HTTPException
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..model_registry import model_transaction
from ..prompt_settings import read_prompts
from ..storage import (
    Conversation,
    McpServer,
    SkillDraft,
    SkillRevision,
    Task,
    TaskInput,
    User,
)
from . import sharing, workflow_dependencies
from .authoring import interrupted_draft
from .capabilities import authorize_invocation, request_identity, select_capabilities
from .delivery import Delivery, available_deliveries
from .dispatch import Dispatch
from .mcp_config import decrypt
from .mcp_grants import agent_servers, connection_grant
from .operations import identity
from .publication import (
    Revision,
    RevisionCheck,
    active_agent,
    live_version,
    trial_version,
)
from .result_schema import InvalidSchema, freeze_schema
from .skills import default_assistant_skills, freeze_skills
from .web_tools import search_route


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    prompt: str = Field(min_length=1, max_length=32000)
    quote: str | None = None
    skills: list[dict] = Field(default_factory=list)
    agent_id: str | None = None
    # Root: the user's selection for this request. Child: the actual subset received.
    input_ids: list[str] = Field(default_factory=list)
    version_id: str | None = None


class TrialRequest(RevisionCheck):
    prompt: str = Field(max_length=32000, pattern=r"\S")
    request_id: str = Field(max_length=128, pattern=r"\S")
    card_id: uuid.UUID


class TrialSubmission(Submission):
    # The request may be replayed after the candidate changed or went live.
    expected_revision: Revision
    card_id: uuid.UUID


class TrialStarted(BaseModel):
    conversation_id: str
    task_id: str
    version_id: str
    revision: Revision


class InvalidResultSchema(HTTPException):
    """Only public guidance about the declaration, never values from a result."""


ShareTitle = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=140, pattern=r"^[^\r\n]+$"
    ),
]


class DelegatedSubmission(Submission):
    share_as: ShareTitle | None = None
    delivery: Delivery
    result_schema: dict | None = Field(default=None, validate_default=True)

    @field_validator("result_schema")
    @classmethod
    def check_schema(cls, value: dict | None, info: ValidationInfo) -> dict | None:
        if info.data.get("delivery") == "structured":
            if value is None:
                raise InvalidResultSchema(
                    422, "structured 交付需要指定 result_schema。"
                )
            try:
                return freeze_schema(value)
            except InvalidSchema as exc:
                raise InvalidResultSchema(422, str(exc)) from None
        if value is not None:
            raise InvalidResultSchema(422, "result_schema 只能用于 structured 交付。")
        return None


class ExecutionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 2
    trial: bool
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
    mcp_access_id: str | None = None
    checkpoint: str | None
    source_session: str | None
    interrupted_draft: dict | None = None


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


def _freeze_connection(item: McpServer, settings: Settings) -> dict:
    return {
        **connection_grant(item),
        "tool_loading": decrypt(settings, item)["toolLoading"],
    }


async def file_grants(session, conversation, parent, ids):
    if parent:
        available = await sharing.delegable_files(session, parent, set(ids))
        if len(available) != len(ids):
            raise HTTPException(404, "Input unavailable")
        return [available[key] for key in sorted(available)]
    rows = await sharing.conversation_files(session, conversation)
    if not set(ids).issubset(row.id for row in rows):
        raise HTTPException(404, "选中的协作文件不可用，请重新选择。")
    return [row.grant for row in rows]


def conversation_model(settings: Settings, conversation: Conversation) -> dict:
    profile = settings.resolve_model(conversation.model_id)
    if (
        conversation.reasoning != "default"
        and conversation.reasoning not in profile.effort_ids
    ):
        raise ValueError("Selected reasoning level is no longer supported")
    return profile.snapshot(conversation.reasoning)


async def create_task(
    session: AsyncSession,
    settings: Settings,
    dispatch: Dispatch,
    conversation: Conversation,
    request: Submission,
    key: str | None = None,
    *,
    parent: Task | None = None,
    background_from: Task | None = None,
    background_title: str | None = None,
    previous: Task | None = None,
    retry_of: str | None = None,
    workflow_node: str | None = None,
) -> Task:
    if (parent is not None) != isinstance(request, DelegatedSubmission):
        raise ValueError("A delivery type is required only for a delegation")
    if (parent is None) != (key is not None):
        raise ValueError("Only root submissions have a request ID")
    sender = parent or background_from
    owner = conversation.user_id
    user = await session.get(User, owner)
    if not user or not user.is_active:
        raise HTTPException(403, "Account unavailable")
    prompts = read_prompts(settings)
    selected = request.agent_id
    trial = parent is None and conversation.trial_revision is not None
    base: dict = {}
    version_id = "assistant-v1"
    mcp_access_id = None
    try:
        if parent and parent.workflow_version_id:
            if (
                not workflow_node
                or not isinstance(request, DelegatedSubmission)
                or request.input_ids
                or request.share_as
                or not selected
            ):
                raise HTTPException(403, "工作流仅允许已绑定的智能体节点派工。")
            version, servers, grant = await workflow_dependencies.for_child(
                session, parent, workflow_node, request
            )
            version_id, base = version.id, version.definition
            effective = dict(base)
            mcp_access_id = grant["mcp_access_id"]
        elif selected:
            agent = await active_agent(
                session, selected, trial_owner=owner if trial else None, write=trial
            )
            if trial:
                version = await trial_version(session, agent, conversation)
            else:
                expected = (
                    (request.version_id or agent.published_version)
                    if sender
                    else conversation.agent_version
                )
                version = await live_version(session, agent, expected)
                await freeze_skills(session, version.definition.get("skills", []))
            version_id, base = version.id, version.definition
            if (
                isinstance(request, DelegatedSubmission)
                and request.share_as
                and base.get("shareable") is not True
            ):
                raise HTTPException(422, "此版本未开放共享，请省略 share_as。")
            effective = dict(base)
            servers, mcp_access_id = await agent_servers(
                session, agent, version.id, base.get("mcps", []), owner
            )
        elif background_from:
            # The general worker has no personal bindings or authoring rights.
            # Only a named worker may bring its own published skills.
            effective = {
                "name": "通用执行助手",
                "instructions": (
                    "独立完成交给你的工作，必要时向用户提问。"
                    "交付结果、依据和未解决的问题。"
                ),
                "tools": [
                    name
                    for name in ("collaboration", "web", "execution")
                    if name in background_from.definition.get("tools", [])
                ],
                "skills": [],
            }
            servers = []
        else:
            effective = await default_definition(
                session, user, conversation, prompts.assistant
            )
            servers = (
                []
                if conversation.skill_trial
                else await session.scalars(
                    select(McpServer)
                    .where(McpServer.owner_id == owner, McpServer.enabled.is_(True))
                    .order_by(McpServer.name)
                    .with_for_update(read=True)
                )
            )
        if not sender:
            await select_capabilities(
                session,
                owner,
                request.prompt,
                effective,
                request.skills,
                pinned=bool(selected or conversation.skill_trial),
            )
            if trial and effective.get("skills", []) != base.get("skills", []):
                raise HTTPException(422, "试运行只能使用草稿绑定的技能。")
            model = conversation_model(settings, conversation)
        else:
            model = sender.model
        await authorize_invocation(
            session, effective, request.prompt if not sender else None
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
    # Assignments never inherit the conversation history or workspace.
    if sender:
        prior = {}
    # Only invocation-specific Skill selection can differ from a version.
    # The original picker input already lives in the request body.
    definition = effective
    if selected:
        definition = {}
        if effective.get("skills", []) != base.get("skills", []):
            definition["skills"] = effective["skills"]
    spec = ExecutionSpec(
        agent_id=selected,
        trial=trial,
        agent_name=effective["name"],
        definition=definition,
        model=model,
        platform_prompt=prompts.platform,
        run_timeout=settings.run_timeout,
        max_tasks_per_root=sender.inputs.execution_spec["max_tasks_per_root"]
        if sender
        else settings.max_tasks_per_root,
        task_request_limit=settings.task_request_limit,
        search=search_route(settings) if "web" in effective.get("tools", []) else None,
        grants=await file_grants(session, conversation, sender, request.input_ids),
        mcp_access_id=mcp_access_id,
        mcps=[_freeze_connection(s, settings) for s in servers],
        checkpoint=prior.get("checkpoint"),
        source_session=prior.get("source_session"),
        interrupted_draft=await interrupted_draft(session, previous, conversation)
        if previous and not parent and not selected and not retry_of
        else None,
    )
    if isinstance(
        request, DelegatedSubmission
    ) and request.delivery not in available_deliveries(
        effective.get("tools"), spec.mcps
    ):
        raise HTTPException(
            422, "该版本只能提交分析报告，请选择具备所需来源的已发布版本。"
        )
    task = Task(
        id=tid,
        owner_id=owner,
        conversation_id=conversation.id,
        request_key=key,
        parent_id=parent.id if parent else None,
        background_for=background_from.id if background_from else None,
        root_id=parent.root_id if parent else tid,
        version_id=version_id,
        inputs=TaskInput(
            request_body={
                **request.model_dump(mode="json"),
                **(
                    {"background_title": background_title}
                    if background_from and background_title
                    else {}
                ),
            },
            execution_spec={
                **spec.model_dump(mode="json"),
                **(
                    {"workflow_node": workflow_node}
                    if parent and parent.workflow_version_id
                    else {}
                ),
            },
            session_key=session_key,
            start_after_entry=prior.get("head"),
            retry_of=retry_of,
        ),
    )
    if not previous and not sender and conversation.title == "新对话":
        title = request.prompt
        # A selected example starts with a machine command. Keep the original
        # prompt for execution and use the question for the conversation list.
        command, _, question = title.partition(" ")
        if question.strip() and any(
            command == "/" + skill["name"]
            and any(ref["id"] == skill["id"] for ref in request.skills)
            for skill in effective.get("skills", [])
        ):
            title = question
        conversation.title = Conversation.suggested_title(title)
    session.add(task)
    await dispatch.enqueue(session, "execute_task", tid, tid)
    return task


@asynccontextmanager
async def admission_session(service) -> AsyncIterator[AsyncSession]:
    try:
        async with model_transaction(service.settings, service.db) as session:
            yield session
    except IntegrityError as exc:
        # The same key may race across different locked conversations or agents.
        if "uq_task_request" not in str(exc.orig):
            raise
        raise HTTPException(409, "请求编号已被使用") from None


async def admitted(
    session: AsyncSession,
    owner: uuid.UUID,
    key: str,
    request: Submission,
    conversation_id: str | None = None,
) -> Task | None:
    """Match a retry before checking current state, including the original card."""
    existing = await session.scalar(
        select(Task).where(
            Task.owner_id == owner,
            Task.foreground,
            ~Task.is_report,
            Task.request_key == key,
        )
    )
    if existing and (
        (conversation_id is not None and existing.conversation_id != conversation_id)
        or identity(existing.inputs.request_body)
        != identity(request.model_dump(mode="json"))
    ):
        raise HTTPException(409, "请求编号已被不同的输入使用")
    return existing


async def admit_trial(
    service, owner: uuid.UUID, agent_id: str, body: TrialRequest
) -> TrialStarted:
    """The author submits just one example. Never copy the editing session."""
    request = TrialSubmission(
        prompt=body.prompt,
        agent_id=agent_id,
        expected_revision=body.expected_revision,
        card_id=body.card_id,
    )
    async with admission_session(service) as session:
        # Serialize duplicate clicks before creating the private conversation.
        await active_agent(session, agent_id, trial_owner=owner, write=True)
        task = await admitted(session, owner, body.request_id, request)
        if task:
            chat = await session.get(Conversation, task.conversation_id)
            if chat is None or chat.user_id != owner:
                raise HTTPException(404, "试运行对话不存在。")
        else:
            chat = Conversation(
                id=str(uuid.uuid4()),
                user_id=owner,
                agent_id=agent_id,
                trial_revision=body.expected_revision,
                trial_card_id=body.card_id,
                memory_enabled=False,
            )
            session.add(chat)
            await session.flush()
            task = await create_task(
                session, service.settings, service, chat, request, body.request_id
            )
        assert chat.trial_revision is not None and task.version_id is not None
        return TrialStarted(
            conversation_id=chat.id,
            task_id=task.id,
            version_id=task.version_id,
            revision=chat.trial_revision,
        )


async def admit_root(
    service,
    owner,
    cid,
    prompt,
    request_id,
    *,
    skills=None,
    delegable_file_ids: list[str] | None = None,
    quote=None,
    expected_published_version=None,
) -> str:
    if not request_id.strip() or len(request_id) > 128 or not prompt.strip():
        raise HTTPException(422, "消息和请求编号不能为空")
    async with admission_session(service) as session:
        conv = await owned_conversation(session, owner, cid)
        if conv.workflow_draft_id:
            raise HTTPException(409, "请在工作流编辑器中开始新的试跑。")
        request = Submission(
            agent_id=conv.agent_id,
            prompt=prompt,
            quote=quote,
            skills=request_identity(skills or [])["skills"],
            input_ids=sorted(set(delegable_file_ids or [])),
        )
        existing = await admitted(session, owner, request_id, request, cid)
        if existing:
            return existing.id
        if expected_published_version is not None and (
            conv.trial_revision is not None
            or conv.agent_version != expected_published_version
        ):
            raise HTTPException(409, "对话使用的智能体版本已变更，请刷新后重试。")
        previous = await session.scalar(
            select(Task)
            .where(
                Task.conversation_id == cid,
                Task.owner_id == owner,
                Task.foreground,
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
