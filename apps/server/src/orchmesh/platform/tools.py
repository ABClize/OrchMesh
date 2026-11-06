"""Platform business tools; DSH supplies the agent loop and execution tools."""

import uuid

from fastapi import HTTPException
from sqlalchemy import select

from ..storage import AgentDefinition, Memory, Preference, Task, ToolReceipt
from .tool_errors import PlatformToolError, validate_tool_arguments


def definitions(
    creator: bool,
    skill_admin: bool = False,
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
            "name": "request_execution",
            "description": (
                "Enable isolated code execution for this task if needed, then "
                "continue with its read/write/command tools. "
                "If already enabled, returns execution_ready without restarting. "
                "Bound Skill references can already be read with read; "
                "this is needed for running scripts or writing files. "
                "Files under /workspace persist across tasks in the same main "
                "conversation; delegated tasks have separate workspaces. "
                "Keep reusable scripts, dependencies and work files under "
                "/workspace. Submit final files with present for download. "
                "The task container and /tmp are discarded when the task ends."
            ),
            "parameters": {},
        },
        {
            "name": "discover_agents",
            "description": (
                "Query the live catalog of published reusable agents. "
                "The default OrchMesh prompt already includes a published-agent "
                "catalog. Use this to refresh it during execution, or to obtain "
                "it when no catalog is included in this task. "
                "Returns agent IDs for start_agent_task. Drafts are excluded. "
                "Existing assignments are shown by collaboration_status."
            ),
            "parameters": {},
        },
        {
            "name": "collaboration_status",
            "description": (
                "Inspect ancestor and sibling task assignments before "
                "delegating. Reuse existing work instead of repeating it."
            ),
            "parameters": {},
        },
        {
            "name": "start_agent_task",
            "description": (
                "Start a distinct published agent task through A2A and immediately "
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
                "before waiting. Failed/stopped tasks return their status too. "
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
                "use these IDs for waits or result reads."
            ),
            "parameters": {},
        },
        {
            "name": "get_task_result",
            "description": (
                "Read final output explicitly after checking task status. "
                "An active task returns only status; use wait_for_tasks before reading "
                "again. Settled tasks return available final output, not history."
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
    if creator or agent_author:
        tools.append(
            {
                "name": "list_mcp_servers",
                "description": (
                    "List the user's MCP connections and binding IDs. No credentials. "
                    "Selected connections are shared by callers of the published agent."
                    " orchmesh_enabled controls only the main assistant; any listed "
                    "connection may be bound to another agent."
                ),
                "parameters": {},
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
                    "Search the public Skill marketplace by name and description. "
                    "Use query keywords to find candidates for installation or agent "
                    "configuration. Returns IDs, revisions and paginated metadata. "
                    "An empty query browses the marketplace. Results are marketplace "
                    "candidates, not this task's available or loaded Skills. "
                    "Preview a result with inspect_skill(id, scope=catalog). "
                    "Searching never installs, registers or loads a Skill."
                ),
                "parameters": {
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
        if creator and skill_admin:
            tools.append(
                {
                    "name": "import_skill",
                    "description": (
                        "Import a user-requested Skill. Administrator only. "
                        "Does not bind or publish an agent."
                    ),
                    "parameters": {
                        "source": {"type": "string", "required": True},
                        "name": {"type": "string", "required": True},
                        "replace_id": {"type": "string"},
                        "revision": {"type": "string"},
                    },
                }
            )
            tools.append(
                {
                    "name": "edit_skill_file",
                    "description": (
                        "Edit a public Skill text resource with revision check. "
                        "Administrator only."
                    ),
                    "parameters": {
                        "id": {"type": "string", "required": True},
                        "revision": {"type": "string", "required": True},
                        "path": {"type": "string", "required": True},
                        "content": {"type": "string", "required": True},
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


async def invoke(engine, task: Task, name: str, args: dict, call_id: str):
    if (
        name not in {tool["name"] for tool in definitions(True, True, True, True)}
        and name != "list_skills"
    ):
        raise ValueError("Unknown platform tool")
    key = f"{task.id}:{call_id}"
    async with engine.db.sessions() as session:
        receipt = await session.get(ToolReceipt, key)
        if receipt:
            return receipt.result
    if name == "save_skill_draft":
        from .skill_authoring import save_from_task

        return await save_from_task(engine, task, args, key)
    if name in (
        "find_skill",
        "list_skills",
        "import_skill",
        "edit_skill_file",
        "inspect_skill",
        "list_agent_drafts",
        "list_mcp_servers",
    ):
        from .skill_tools import manage

        result = await manage(engine, task, name, args, key)
    elif name in (
        "start_agent_task",
        "wait_for_tasks",
        "get_task_result",
        "list_agent_tasks",
    ):
        if engine.protocol is None:
            raise RuntimeError("A2A service unavailable")
        if name == "start_agent_task":
            result = await engine.protocol.start(task, args)
        elif name == "wait_for_tasks":
            result = await engine.protocol.collect(
                task, args["task_ids"], args.get("mode", "all")
            )
        elif name == "get_task_result":
            result = await engine.protocol.read_result(task, args["task_id"])
        elif name == "list_agent_tasks":
            result = {"tasks": await engine.protocol.statuses(task)}
    else:
        async with engine.db.sessions.begin() as session:
            if name == "search_knowledge":
                from .knowledge import search

                result = await search(session, task, args["query"])
            elif name == "remember_preference":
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
                result = {
                    "memory_id": identifier,
                    "status": "saved",
                    "scope": "agent" if task.agent_id else "personal",
                }
            elif name == "request_execution":
                saved = await session.get(Task, task.id)
                status = "execution_ready" if saved.sandbox else "execution_requested"
                saved.sandbox = True
                result = {"status": status, "workspace": "/workspace"}
            elif name == "discover_agents":
                from .catalog import published_agent_catalog

                agents = await published_agent_catalog(session)
                result = {
                    "source": "published_agent_catalog",
                    "total": len(agents),
                    "notice": (
                        "这是平台内已发布、未下架的智能体目录，"
                        "不包含草稿，也不是当前已启动的子任务。"
                        "用返回的 id 调用 start_agent_task；"
                        "查询现有协作分工使用 collaboration_status。"
                    ),
                    "agents": agents,
                }
            elif name == "collaboration_status":
                tasks = (
                    await session.scalars(
                        select(Task).where(
                            Task.root_id == task.root_id, Task.owner_id == task.owner_id
                        )
                    )
                ).all()
                result = {
                    "tasks": [
                        {
                            "id": row.id,
                            "parent": row.parent_id,
                            "agent": row.agent_id,
                            "task": row.prompt,
                            "status": row.status,
                        }
                        for row in tasks
                    ]
                }
            elif name == "save_agent_draft":
                from ..storage import Conversation
                from .authoring import agent_author

                saved = await session.get(Task, task.id, with_for_update=True)
                conversation = (
                    await session.get(Conversation, saved.conversation_id)
                    if saved
                    else None
                )
                if (
                    not saved
                    or saved.owner_id != task.owner_id
                    or not agent_author(saved, conversation)
                ):
                    raise PlatformToolError(
                        "AUTHORING_UNAVAILABLE",
                        "Draft authoring unavailable; "
                        "use your default OrchMesh conversation.",
                    )
                receipt = await session.get(ToolReceipt, key)
                if receipt:
                    return receipt.result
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
                result = {
                    "kind": "orchmesh.agent-draft",
                    "draft_id": identifier,
                    "status": "draft",
                    "definition": definition,
                }
            else:
                raise ValueError("Unknown platform tool")
            session.add(ToolReceipt(id=key, task_id=task.id, result=result))
        return result
    async with engine.db.sessions.begin() as session:
        if await session.get(ToolReceipt, key) is None:
            session.add(ToolReceipt(id=key, task_id=task.id, result=result))
    return result
