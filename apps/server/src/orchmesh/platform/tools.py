"""Authorized operations exposed to an agent as a Pydantic AI dynamic toolset."""

import uuid

from fastapi import HTTPException
from pydantic_ai import CallDeferred

from ..storage import AgentDefinition, Memory, Operation, Preference, Task
from .coordination import Claim, authorized, delegate, task_result, task_statuses
from .operations import check_receipt, local_receipt
from .tool_errors import PlatformToolError, validate_tool_arguments

COLLABORATION = frozenset(
    {
        "start_agent_task",
        "wait_for_tasks",
        "get_task_result",
        "discover_agents",
        "list_agent_tasks",
    }
)


def definitions(
    skill_author: bool = False,
    agent_author: bool = False,
) -> list[dict]:
    tools = [
        {
            "name": "search_knowledge",
            "description": (
                "Search the agent version's knowledge or your own private "
                "assistant knowledge. query must be non-empty, up to 1000 characters. "
                "Returns at most 10 matching sources; cite the source title. "
                "Read reason/message: no_authorized_knowledge means there are no "
                "searchable documents; no_match means documents were searched "
                "but no content matched."
            ),
            "parameters": {"query": {"type": "string", "required": True}},
        },
        {
            "name": "remember_preference",
            "description": (
                "Remember a stable user preference explicitly expressed by the user. "
                "content must be non-empty, up to 32000 characters. Saves globally "
                "in OrchMesh, or for the current custom agent when one is active. "
                "Do not store task results or secrets as personal habits."
            ),
            "parameters": {"content": {"type": "string", "required": True}},
        },
        {
            "name": "discover_agents",
            "description": (
                "Query the live catalog of published reusable agents. "
                "The default OrchMesh prompt already includes a published-agent "
                "catalog. Use this to refresh it during execution, or to obtain "
                "it when no catalog is included in this task. "
                "Returns agent IDs for start_agent_task. Drafts are excluded. "
                "Existing assignments are shown by list_agent_tasks."
            ),
            "parameters": {},
        },
        {
            "name": "start_agent_task",
            "description": (
                "Start a distinct published agent task and immediately "
                "return its task_id without waiting. Start independent tasks first, "
                "continue your own work, then wait_for_tasks for status "
                "and get_task_result for output. "
                "Reuse work_key for the same assignment; never duplicate work."
            ),
            "parameters": {
                "agent_id": {
                    "type": "string",
                    "required": True,
                    "description": "Copy the exact id from discover_agents.",
                },
                "task": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Assignment, necessary inputs and expected deliverable."
                    ),
                },
                "input_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Grant these file IDs to this subtask.",
                },
                "version_id": {
                    "type": "string",
                    "description": "Optional published version from discover_agents.",
                },
                "retry_of": {
                    "type": "string",
                    "description": "Failed task ID to redo with a new work key.",
                },
                "work_key": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "Stable key, 1..70 characters; reuse only for the same "
                        "agent and task text."
                    ),
                },
            },
        },
        {
            "name": "wait_for_tasks",
            "description": (
                "Wait for any or all specified task_ids and return statuses ONLY. "
                "Read output explicitly with get_task_result. Start independent tasks "
                "before waiting. Failed/cancelled tasks return their status too. "
                "Never wait on yourself or an ancestor."
            ),
            "parameters": {
                "mode": {
                    "type": "string",
                    "enum": ["any", "all"],
                    "description": (
                        "Defaults to all. any returns when at least one task settles."
                    ),
                },
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": (
                        "Non-empty array of task_id values copied from "
                        "start_agent_task or list_agent_tasks."
                    ),
                },
            },
        },
        {
            "name": "list_agent_tasks",
            "description": (
                "List this collaboration's task_id values and statuses; "
                "use any listed ID for a wait. Results require your own delegation."
            ),
            "parameters": {},
        },
        {
            "name": "get_task_result",
            "description": (
                "Collect your own delegated or reused task's final result and files. "
                "Active tasks return status only. Use wait_for_tasks first. "
                "Read delivered files at input_path or pass their IDs in input_ids."
            ),
            "parameters": {"task_id": {"type": "string", "required": True}},
        },
    ]
    if skill_author:
        tools.append(
            {
                "name": "save_skill_draft",
                "description": (
                    "Save a complete directory from this task's /workspace/ "
                    "as the user's private draft. Write SKILL.md and all resources "
                    "first. Returns draft_id after validation and persistence. "
                    "The user submits for review in the UI; this never publishes. "
                    "To update, copy id and integer version from "
                    "inspect_skill(scope=mine). "
                    "Pending submissions stay frozen."
                ),
                "parameters": {
                    "path": {"type": "string", "required": True},
                    "id": {"type": "string"},
                    "version": {"type": "integer"},
                },
            }
        )
    if agent_author:
        tools.append(
            {
                "name": "list_mcp_servers",
                "description": (
                    "For agent authoring, list owned MCP binding IDs and up to five "
                    "probed tools per connection. Narrow by query. Use search_tools "
                    "to find deferred tools. Publishing shares selected connections. "
                    "orchmesh_enabled controls only the main assistant."
                ),
                "parameters": {"query": {"type": "string", "maxLength": 256}},
            }
        )
        tools.extend(
            [
                {
                    "name": "inspect_skill",
                    "description": (
                        "Preview instructions and resource names; never loads a Skill. "
                        "Defaults to the user's own Skills. Use scope=current for "
                        "the exact frozen task version, or scope=catalog to preview "
                        "public marketplace results from find_skill. "
                        "Supply id or an exact name; use names for known skills. "
                        "If both are given, both must identify the same Skill."
                    ),
                    "parameters": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "scope": {
                            "type": "string",
                            "enum": ["mine", "current", "catalog"],
                        },
                    },
                },
                {
                    "name": "list_agent_drafts",
                    "description": "Read your agent drafts before editing.",
                    "parameters": {},
                },
            ]
        )
        tools.append(
            {
                "name": "find_skill",
                "description": (
                    "Search skills. Defaults to the public marketplace. "
                    "Use scope=mine for personal skills and drafts, "
                    "scope=current for this task. "
                    "Use query keywords to find candidates for installation or agent "
                    "configuration. Returns IDs, revisions and paginated metadata. "
                    "An empty query browses the selected scope. "
                    "Preview a result with inspect_skill(id, scope=catalog). "
                    "Searching never installs, registers or loads a Skill."
                ),
                "parameters": {
                    "scope": {"type": "string", "enum": ["mine", "current", "catalog"]},
                    "query": {
                        "type": "string",
                        "description": (
                            "Name/description keywords, up to 200 characters; "
                            "empty to browse."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Page size: 1 to 50; defaults to 10.",
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Nonnegative result offset; defaults to 0.",
                    },
                },
            }
        )
        tools.append(
            {
                "name": "save_agent_draft",
                "description": (
                    "Save an editable reusable agent draft. "
                    "Create with name and instructions; description defaults to empty. "
                    "Edit by id from list_agent_drafts, sending only changed fields. "
                    "Omitted fields retain values; [] clears a resource binding. "
                    "Publication requires explicit user confirmation."
                ),
                "parameters": {
                    "tools": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Allowed capabilities: collaboration, execution, web; "
                            "new agents default to execution and web. "
                            "Enable collaboration when needed; use [] for none. "
                            "Omitting tools on an edit preserves the existing choice."
                        ),
                    },
                    "skills": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {
                                "id": {"type": "string", "required": True},
                                "revision": {"type": "string", "required": True},
                            },
                        },
                    },
                    "knowledge_ids": {"type": "array", "items": {"type": "string"}},
                    "mcps": {
                        "type": "array",
                        "description": (
                            "MCP bindings from list_mcp_servers, as {id} objects. "
                            "Published agent callers share these connections. "
                            "Omit on edit to preserve bindings; [] removes them."
                        ),
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "properties": {"id": {"type": "string", "required": True}},
                        },
                    },
                    "id": {
                        "type": "string",
                        "description": "Existing draft ID, omit for a new draft",
                    },
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "instructions": {"type": "string"},
                },
            }
        )
    return tools


async def save_agent(session, task, args, key):
    from ..storage import Conversation
    from .authoring import agent_author

    saved = await session.get(Task, task.id, with_for_update=True)
    conversation = (
        await session.get(Conversation, saved.conversation_id) if saved else None
    )
    if (
        not saved
        or saved.owner_id != task.owner_id
        or not agent_author(saved, conversation)
    ):
        raise PlatformToolError(
            "AUTHORING_UNAVAILABLE",
            "Draft authoring unavailable; use your default OrchMesh conversation.",
        )
    identifier = args.get("id") or str(uuid.uuid5(uuid.NAMESPACE_URL, key))
    agent = await session.get(
        AgentDefinition,
        identifier,
        with_for_update=True,
        populate_existing=True,
    )
    if args.get("id") and agent is None:
        raise PlatformToolError(
            "AGENT_DRAFT_NOT_FOUND",
            "Draft not found; copy an id from list_agent_drafts. "
            "Omit id only to create a new agent.",
        )
    if agent and (agent.owner_id != task.owner_id or agent.archived):
        raise PlatformToolError(
            "AGENT_DRAFT_UNAVAILABLE",
            "Draft ownership mismatch or archived draft; "
            "use an editable id from list_agent_drafts.",
        )
    from .catalog import Definition

    definition = validate_tool_arguments(
        Definition,
        {
            **(agent.draft if agent else {}),
            **{k: v for k, v in args.items() if k != "id"},
        },
    ).model_dump()
    from .skills import freeze_skills

    try:
        await freeze_skills(session, definition["skills"])
    except ValueError:
        raise PlatformToolError(
            "SKILL_BINDING_UNAVAILABLE",
            "Skill binding unavailable; use find_skill and "
            "inspect_skill(scope=catalog) to check id and revision.",
        ) from None
    from .mcp import freeze_agent_mcps

    try:
        await freeze_agent_mcps(session, task.owner_id, definition["mcps"])
    except HTTPException as error:
        if error.status_code != 422:
            raise
        raise PlatformToolError(
            "MCP_BINDING_UNAVAILABLE",
            "MCP binding unavailable; copy owned connection IDs "
            "from list_mcp_servers. The OrchMesh switch does not "
            "control other agents' bindings.",
        ) from None
    from ..storage import Knowledge

    for knowledge_id in definition["knowledge_ids"]:
        knowledge = await session.get(Knowledge, knowledge_id)
        if not knowledge or knowledge.owner_id != task.owner_id:
            raise PlatformToolError(
                "KNOWLEDGE_UNAVAILABLE",
                "Knowledge must belong to the author; "
                "check the selected knowledge_ids.",
            )
    if agent is None:
        agent = AgentDefinition(
            id=identifier, owner_id=task.owner_id, name=definition["name"]
        )
        session.add(agent)
    agent.name, agent.description, agent.draft = (
        definition["name"],
        definition["description"],
        definition,
    )
    return {
        "kind": "orchmesh.agent-draft",
        "draft_id": identifier,
        "status": "draft",
        "definition": definition,
    }


async def remember(session, task, args, key):
    preference = await session.get(Preference, task.owner_id)
    if preference and not preference.memory_enabled:
        raise PlatformToolError(
            "MEMORY_DISABLED",
            "Memory is disabled by the user; continue without saving.",
        )
    content = args["content"].strip()
    if not content or len(content) > 32000:
        raise PlatformToolError(
            "INVALID_MEMORY",
            "content must be non-empty and at most 32000 characters.",
        )
    identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
    session.add(
        Memory(
            id=identifier,
            owner_id=task.owner_id,
            agent_id=task.agent_id,
            content=content,
        )
    )
    return {
        "memory_id": identifier,
        "status": "saved",
        "scope": "agent" if task.agent_id else "personal",
    }


async def invoke(service, token: Claim, name: str, args: dict, key: str):
    if name == "start_agent_task":
        try:
            return await delegate(service, token, key, **args)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            raise PlatformToolError(
                "AGENT_UNAVAILABLE",
                "智能体或文件不可用，请用 discover_agents 核对已发布版本和文件授权。",
            ) from None
    if name == "get_task_result":
        try:
            return await task_result(service, token, args["task_id"])
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            raise PlatformToolError(
                "TASK_UNAVAILABLE",
                "请用 list_agent_tasks 核对编号。仅可领取自己委派或已复用任务的结果。",
            ) from None
    if name == "list_agent_tasks":
        return {"tasks": await task_statuses(service, token)}
    if name == "save_skill_draft":
        from .skill_authoring import save_from_task

        return await save_from_task(service, token, args, key)
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token, collaboration=name in COLLABORATION)
        if name == "wait_for_tasks":
            if not args["task_ids"] or len(args["task_ids"]) > 128:
                raise PlatformToolError(
                    "INVALID_TARGETS",
                    "请用 list_agent_tasks 获取 1 至 128 个任务编号。",
                )
            raise CallDeferred()
        if name == "discover_agents":
            from .catalog import published_agent_catalog

            agents = await published_agent_catalog(session)
            return {
                "source": "published_agent_catalog",
                "total": len(agents),
                "agents": agents,
            }
        if name == "search_knowledge":
            from .knowledge import search

            return await search(session, task, args["query"])
        if name in (
            "find_skill",
            "inspect_skill",
            "list_agent_drafts",
            "list_mcp_servers",
        ):
            from .skill_tools import manage

            return await manage(session, task, name, args)

        if existing := await session.get(Operation, (task.id, key)):
            receipt = check_receipt(existing, name, args)
            if not receipt:
                raise ValueError("Missing receipt")
            return receipt["result"]
        if name == "remember_preference":
            result = await remember(session, task, args, key)
        elif name == "save_agent_draft":
            result = await save_agent(session, task, args, key)
        else:
            raise PlatformToolError("UNAVAILABLE", "This tool is unavailable.")
        session.add(local_receipt(task, key, name, args, result))
        return result
