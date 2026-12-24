"""Authoring tools owned by a default assistant conversation."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import MISSING, Field, StrictBool
from pydantic_ai import RunContext, ToolReturn
from pydantic_ai.toolsets import FunctionToolset
from pydantic_core import to_jsonable_python
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, Conversation, Task
from . import skill_tools
from .authoring import agent_author
from .catalog import (
    SUMMARY_LENGTH,
    Keywords,
    PageOffset,
    PageSize,
    page_info,
    search_catalog,
)
from .coordination import authorized
from .dependencies import RunDeps, operation_key
from .mcp import McpBinding, agent_mcp_choices
from .operations import apply_local
from .publication import (
    MAX_BINDINGS,
    AgentDescription,
    AgentDraftInput,
    AgentInstructions,
    AgentName,
    Capability,
    Revision,
    SkillBinding,
    save_draft,
    successful_trials,
)
from .skill_authoring import save_from_task
from .tool_errors import PlatformToolError, validate_tool_arguments

Example = Annotated[str, Field(max_length=32000, pattern=r"\S")]
DraftAction = Literal["trial", "publish"]
Identifier = Annotated[str, Field(min_length=1, max_length=64)]
SkillRefs = Annotated[list[SkillBinding], Field(max_length=MAX_BINDINGS)]
McpRefs = Annotated[list[McpBinding], Field(max_length=MAX_BINDINGS)]


def register(group: FunctionToolset[RunDeps]) -> None:
    group.add_function(list_mcp_servers)
    group.add_function(inspect_skill)
    group.add_function(list_agent_drafts)
    group.add_function(find_skill)
    group.add_function(save_agent_draft)


@asynccontextmanager
async def author_session(
    ctx: RunContext[RunDeps],
) -> AsyncIterator[tuple[AsyncSession, Task]]:
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        conversation = await session.get(Conversation, task.conversation_id)
        if not agent_author(task, conversation):
            raise PlatformToolError(
                "AUTHORING_UNAVAILABLE",
                "Draft authoring unavailable. Use your default OrchMesh conversation.",
            )
        yield session, task


async def find_skill(
    ctx: RunContext[RunDeps],
    scope: skill_tools.Scope = "catalog",
    query: Keywords = "",
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 5,
    offset: PageOffset = 0,
):
    """Search public Skill metadata by keywords, or browse with an empty query.

    Use scope=mine for personal Skills and drafts, scope=current for this task.
    Preview a public result with inspect_skill(id, scope=catalog). Bind by id
    and revision. Searching never installs, registers or loads a Skill.
    """
    async with author_session(ctx) as (session, task):
        return await skill_tools.search(session, task, scope, query, limit, offset)


async def inspect_skill(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    name: Annotated[str, Field(min_length=1, max_length=128)] | MISSING = MISSING,
    scope: skill_tools.Scope = "mine",
    content_offset: PageOffset = 0,
    file_offset: PageOffset = 0,
):
    """Preview instructions and resource names without loading the Skill.

    Supply id or an exact name. If both are given they must match the same Skill.
    Use current for a frozen version or catalog for a public result.
    Continue long previews with next_content_offset or next_file_offset.
    """
    async with author_session(ctx) as (session, task):
        return await skill_tools.preview(
            session,
            task,
            scope,
            None if id is MISSING else id,
            None if name is MISSING else name,
            content_offset,
            file_offset,
        )


async def _draft_state(session: AsyncSession, agent: AgentDefinition) -> dict:
    # A candidate is created on trial admission, even if the run later fails.
    tested = agent.candidate_version is not None and bool(
        await session.scalar(select(successful_trials(agent).exists()))
    )
    return {
        "revision": agent.revision,
        "candidate_version": agent.candidate_version,
        "published_version": agent.published_version,
        "publication_scope": "所有平台用户",
        "task_reuse": "允许同一主任务内复用已共享的委派任务"
        if agent.draft.get("shareable")
        else "关闭复用，发布后仍可直接使用和接受普通委派",
        "has_successful_trial": tested,
    }


async def _card(
    session: AsyncSession,
    agent: AgentDefinition,
    *,
    changed: list[str],
    example: str | None,
    action: DraftAction | None = None,
) -> dict:
    state = await _draft_state(session, agent)
    if action == "publish" and not state["has_successful_trial"]:
        action = "trial"
    return {
        "kind": "orchmesh.agent-draft",
        "draft_id": agent.id,
        "card_id": str(uuid.uuid4()),
        "status": "draft",
        "name": agent.name,
        **state,
        "changed_fields": changed,
        "definition": agent.draft,
        **({"action": action} if action else {}),
        **({"example": example} if example else {}),
    }


def _display(card: dict) -> ToolReturn:
    # Harness persists the full card. The next provider request needs only
    # the receipt, never another copy of the instructions or sample input.
    receipt = {
        k: v for k, v in card.items() if k not in {"card_id", "definition", "example"}
    }
    receipt["next_step"] = (
        "已展示核对卡，未提交发布。请作者选择成功试跑并亲自确认。"
        if card.get("action") == "publish"
        else "已有试运行卡。仅作者能在卡片上提交样例，助手不能代跑。"
    )
    return ToolReturn(return_value=receipt, metadata={"agent_card": card})


async def list_agent_drafts(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    query: Keywords = "",
    limit: PageSize = 5,
    offset: PageOffset = 0,
    action: DraftAction | MISSING = MISSING,
    example: Example | MISSING = MISSING,
):
    """Find owned summaries. Supply id alone to read one full draft before editing.

    With id, action=trial shows an editable example. action=publish shows
    confirmation after a successful trial, otherwise a trial card. Check the
    returned action. Neither runs a task nor publishes. All platform users
    can use published agents. shareable only enables delegated task reuse.
    """
    if (action is not MISSING and id is MISSING) or (
        example is not MISSING and action != "trial"
    ):
        raise PlatformToolError(
            "INVALID_DRAFT_ACTION",
            "Supply id for an action. Only action=trial accepts an example.",
        )
    async with author_session(ctx) as (session, task):
        owned = (
            AgentDefinition.owner_id == task.owner_id,
            AgentDefinition.archived.is_(False),
        )
        if id is not MISSING:
            agent = await session.scalar(
                select(AgentDefinition).where(*owned, AgentDefinition.id == id)
            )
            if agent is None:
                return {"agents": []}
            if action is not MISSING:
                return _display(
                    await _card(
                        session,
                        agent,
                        changed=[],
                        action=action,
                        example=None if example is MISSING else example,
                    )
                )
            return {
                "agents": [
                    {
                        "id": agent.id,
                        "draft": agent.draft,
                        **await _draft_state(session, agent),
                    }
                ]
            }
        catalog = (
            select(
                AgentDefinition.id,
                AgentDefinition.revision,
                AgentDefinition.name.label("name"),
                AgentDefinition.draft["description"].as_string().label("description"),
            )
            .where(*owned)
            .subquery()
        )
        agents, page = await search_catalog(
            session, catalog, query, limit, offset, match_id=True
        )
        return {**page, "agents": agents}


async def list_mcp_servers(
    ctx: RunContext[RunDeps],
    query: Keywords = "",
    limit: PageSize = 5,
    offset: PageOffset = 0,
):
    """List owned MCP binding IDs and up to five probed tools per connection.

    Narrow by query. Other users must authorize their own accounts. orchmesh_enabled
    controls only the main assistant.
    """
    # Keep an authoring lookup from putting an entire deferred catalog back
    # into the model context. The connection editor retains the full probe.
    async with author_session(ctx) as (session, task):
        choices = await agent_mcp_choices(session, task.owner_id)
    terms = query.casefold().split()
    selected = []
    total = 0
    for choice in choices:
        matches = [
            t
            for t in choice["tools"]
            if all(
                term in (t["name"] + " " + t["description"]).casefold()
                for term in terms
            )
        ]
        if terms and not matches:
            if query != choice["id"] and not all(
                t in choice["name"].casefold() for t in terms
            ):
                continue
            matches = choice["tools"]
        total += 1
        if total <= offset or len(selected) >= limit:
            continue
        selected.append(
            {
                **choice,
                "tool_count": len(choice["tools"]),
                "has_more": len(matches) > 5,
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"][:SUMMARY_LENGTH],
                    }
                    for t in matches[:5]
                ],
            }
        )
    return {**page_info(total, limit, offset), "mcps": selected}


def _supplied(**fields) -> dict:
    # Omission preserves a binding. An empty list explicitly clears it.
    return to_jsonable_python({k: v for k, v in fields.items() if v is not MISSING})


async def save_skill_draft(
    ctx: RunContext[RunDeps],
    path: Annotated[str, Field(min_length=1, max_length=4096)],
    id: Identifier | MISSING = MISSING,
    version: Annotated[int, Field(strict=True, ge=1)] | MISSING = MISSING,
):
    """Save a complete /workspace/ directory as the user's private Skill draft.

    Write SKILL.md and resources first. For updates copy both id and version
    from inspect_skill(scope=mine). The user submits for review in the UI.
    This never publishes and leaves pending submissions frozen.
    """
    return await save_from_task(
        ctx.deps.app,
        ctx.deps.turn.token,
        _supplied(path=path, id=id, version=version),
        operation_key(ctx),
    )


async def save_agent_draft(
    ctx: RunContext[RunDeps],
    id: Identifier | MISSING = MISSING,
    expected_revision: Revision | MISSING = MISSING,
    name: AgentName | MISSING = MISSING,
    description: AgentDescription | MISSING = MISSING,
    instructions: AgentInstructions | MISSING = MISSING,
    tools: list[Capability] | MISSING = MISSING,
    skills: SkillRefs | MISSING = MISSING,
    knowledge_ids: list[str] | MISSING = MISSING,
    mcps: McpRefs | MISSING = MISSING,
    shareable: Annotated[
        StrictBool,
        Field(description="仅控制委派任务复用。发布后所有平台用户都能使用。"),
    ]
    | MISSING = MISSING,
    example: Example | MISSING = MISSING,
):
    """Save an editable agent draft. Publication requires user confirmation.

    Create with name and instructions. Tools default to []. Only enable
    shareable for explicitly requested task reuse. An optional example
    prefills the author's trial form on this card. No second card is needed.
    To edit, read list_agent_drafts(id), pass its id and revision as
    expected_revision and supply only changed fields. Omit both on create.
    Omitted fields retain their values. Use [] to clear bindings. Bind MCP
    connections by id from list_mcp_servers. Others authorize their own accounts.
    """
    args = _supplied(
        id=id,
        expected_revision=expected_revision,
        name=name,
        description=description,
        instructions=instructions,
        tools=tools,
        skills=skills,
        knowledge_ids=knowledge_ids,
        mcps=mcps,
        shareable=shareable,
        example=example,
    )
    async with author_session(ctx) as (session, task):
        result = await apply_local(
            session, task, operation_key(ctx), "save_agent_draft", args, _save_agent
        )
        return (
            _display(result) if result.get("kind") == "orchmesh.agent-draft" else result
        )


async def _save_agent(session: AsyncSession, task: Task, args: dict) -> dict:
    agent = None
    if identifier := args.get("id"):
        agent = await session.get(
            AgentDefinition, identifier, with_for_update=True, populate_existing=True
        )
        if agent is None:
            raise PlatformToolError(
                "AGENT_DRAFT_NOT_FOUND",
                "Draft not found. Copy an id from list_agent_drafts. "
                "Omit id only to create a new agent.",
            )
        if agent.owner_id != task.owner_id or agent.archived:
            raise PlatformToolError(
                "AGENT_DRAFT_UNAVAILABLE",
                "Draft ownership mismatch or archived draft. "
                "Use an editable id from list_agent_drafts.",
            )
    previous = agent.draft if agent else {}
    patch = {k: v for k, v in args.items() if k in AgentDraftInput.model_fields}
    if agent and not patch:
        raise PlatformToolError(
            "EMPTY_DRAFT_EDIT",
            "Supply changed fields or use list_agent_drafts(id, action=...).",
        )
    draft = validate_tool_arguments(AgentDraftInput, {**previous, **patch})
    try:
        agent = await save_draft(
            session, task.owner_id, draft, agent, args.get("expected_revision")
        )
    except HTTPException as error:
        if error.status_code == 409:
            raise PlatformToolError(
                "STALE_DRAFT",
                "Read list_agent_drafts(id) again and reapply only intended "
                "changes with its revision.",
            ) from None
        raise PlatformToolError(
            "INVALID_BINDING",
            f"Check Skill, MCP and Knowledge bindings. {error.detail}",
        ) from None
    # Replace only the automatic title of this creation request. A concurrent
    # rename or another draft in the same conversation must win.
    if not identifier and task.prompt.split(maxsplit=1)[:1] == ["/agent-creator"]:
        await session.execute(
            update(Conversation)
            .where(
                Conversation.id == task.conversation_id,
                Conversation.user_id == task.owner_id,
                Conversation.title == Conversation.suggested_title(task.prompt),
            )
            .values(title=Conversation.suggested_title(f"创建 · {agent.name}"))
        )
    return await _card(
        session,
        agent,
        changed=sorted(k for k in patch if agent.draft[k] != previous.get(k)),
        example=args.get("example"),
    )
