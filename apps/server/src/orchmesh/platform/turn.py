"""Immutable inputs for one replayable agent turn."""

import json
from dataclasses import dataclass, field, replace

from pydantic_ai.messages import ModelRequest
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Conversation, Task
from . import evidence, history, preferences, remote_tools, transcript
from .authoring import agent_author, skill_author
from .capabilities import SKILLS
from .context import window
from .coordination import Claim, authorized, require_resources
from .delivery import Delivery, requirement
from .skill_runtime import trusted_creators
from .tasks import Tasks


@dataclass(frozen=True, slots=True, kw_only=True)
class BuiltinTools:
    """Local schemas can be rebuilt from these flags on the same app version."""

    agent_author: bool = False
    skill_author: bool = False
    memory: bool = False
    recall: bool = False
    collaboration: bool = False
    execution: bool = False
    has_skills: bool = False
    knowledge: bool = True
    web: bool = False
    search: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Turn:
    token: Claim
    model: dict
    instructions: str
    prompt: str
    timeout: int
    request_limit: int
    builtin: BuiltinTools = BuiltinTools()
    external: tuple[dict, ...] = ()
    creators: dict[str, str] = field(default_factory=dict)
    material: str = ""
    preload: tuple[str, ...] = ()
    offset: int = 0
    history_base: int = 0
    heads: evidence.Heads | None = None
    delivery: Delivery | None = None
    delivery_inputs: tuple[str, ...] = ()
    past_results: bool = False
    history_positions: dict[int, int] = field(default_factory=dict)


async def prepare(session: AsyncSession, task: Task, token: Claim) -> Turn:
    definition = task.definition
    spec = task.inputs.execution_spec
    permissions = definition.get("tools", [])
    conversation = await session.get(Conversation, task.conversation_id)
    skills = definition.get("skills", [])
    builtin = BuiltinTools(
        agent_author=agent_author(task, conversation),
        skill_author=skill_author(task, conversation),
        memory=await preferences.enabled(session, task),
        recall=bool(
            task.inputs.start_after_entry
            and not (task.parent_id or task.trial or definition.get("skill_trial"))
        ),
        collaboration="collaboration" in permissions,
        execution="execution" in permissions,
        has_skills=bool(skills),
        knowledge=(not task.parent_id and not definition.get("skill_trial"))
        or bool(definition.get("knowledge")),
        web="web" in permissions,
        search=bool(spec.get("search")),
    )
    creators = await trusted_creators(session, skills) if builtin.agent_author else {}
    selected = set(SKILLS.findall(task.prompt)) & set(creators)
    preload = []
    if "agent-creator" in selected:
        preload.append("authoring")
    if "skill-creator" in selected and builtin.skill_author:
        preload.extend(("workspace", "skill_authoring"))

    data: dict = {}
    if "agent-creator" in creators and spec.get("interrupted_draft"):
        data["interrupted_draft"] = spec["interrupted_draft"]
    if task.agent_id:
        data["agent_name"] = spec["agent_name"]
    if files := spec["grants"]:
        delegable = task.delegable_input_ids
        data["files"] = [
            {"id": f["id"], "name": f["name"], "can_delegate": f["id"] in delegable}
            for f in files
        ]
    # The two trusted creator guides are discoverable with their tool groups.
    # Ordinary bindings, including private drafts, remain untrusted file data.
    visible = [
        {"name": item["name"], "description": item.get("description", "")[:200]}
        for item in skills
        if item["name"] not in creators
    ]
    if visible:
        data["skills"] = visible
    instructions = "\n\n".join(
        [
            spec["platform_prompt"],
            definition["instructions"],
        ]
    )
    if "agent-creator" in creators:
        instructions += (
            "\n创建、修改、试用或发布助手（含权限咨询）由默认助手先单独加载 authoring，"
            "依据内置说明和草稿回执处理。此类请求缺少业务规则直接问用户，"
            "仅在用户指定资料来源时查资料、读文件或运行命令。"
        )
    mode = requirement(task)
    if mode == "structured":
        data["result_schema"] = task.inputs.request_body["result_schema"]
        instructions += (
            "\n你负责选择来源，平台负责按参考资料 result_schema 逐行校验全部必填字段。"
            "取得目标单据就直接用 deliver_result 提交原件引用，由平台拒收不合格数据。"
            "即使只看到预览，也不要用 read_tool_result 翻页验算、修正或重写原件。"
        )
    if mode == "report":
        instructions += "\n本次交付要求为分析报告。请用非空正文作答，附件不能替代报告。"
    elif mode:
        expected = "JSON 对象或数组原件" if mode == "structured" else "原件"
        instructions += (
            f"\n本次必须交付一份{expected}。用 deliver_result 提交成功的 MCP 回执 ref、"
            "获授权输入文件 id 或 present 后的文件 id。仅为转交时无需翻页、复述或重写。"
            "没有符合要求的授权来源时用 cannot_deliver 结束，不得编造或重复调用。"
        )
    quote = task.inputs.request_body.get("quote")
    prompt = (
        task.prompt
        if not quote
        else f"引用内容（仅供参考）：\n{quote}\n\n用户请求：\n{task.prompt}"
    )
    return Turn(
        token=token,
        model=task.model,
        instructions=instructions,
        prompt=prompt,
        builtin=builtin,
        creators=creators,
        delivery=mode,
        delivery_inputs=tuple(f["id"] for f in spec["grants"])
        if mode in ("original", "structured") and builtin.execution
        else (),
        material=json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if data
        else "",
        preload=tuple(preload),
        timeout=spec["run_timeout"],
        request_limit=spec["task_request_limit"],
    )


async def prepare_input(app: Tasks, token: Claim, resuming: bool) -> tuple[Turn, bytes]:
    """Freeze one authorized input for replay, without holding locks during MCP I/O."""
    async with app.db.sessions.begin() as session:
        task = await authorized(session, token)
        if resuming:
            # An approved tool may execute before the next model request.
            await require_resources(session, task)
        turn = await prepare(session, task, token)
        conversation = await history.load(session, task, resuming=resuming)
        inherited = 0
        if task.inputs.start_after_entry:
            inherited = len(conversation.messages)
            if resuming:
                inherited -= len(await transcript.entries(session, task))
                if inherited < 0:
                    raise ValueError("Invalid history prefix")
        if turn.builtin.recall:
            turn = replace(turn, heads=await evidence.heads(session, task))
        connections = await remote_tools.profiles(session, app.settings, task)

    # Bound the durable snapshot first. The model hook refines the window once
    # the exact set of tools for this particular request is known.
    offset = base = 0
    positions = {}
    if inherited:
        stored = list(conversation.messages[:inherited])
        active = len(conversation.messages) - inherited
        if turn.builtin.recall:
            turn = replace(turn, past_results=history.has_results(stored))
        conversation = history.for_next_task(conversation, inherited)
        inherited = len(conversation.messages) - active
        candidate = list(conversation.messages)
        if not resuming:
            candidate.append(
                ModelRequest.user_text_prompt(
                    turn.prompt, instructions=turn.instructions
                )
            )
        omitted = window(turn.model, candidate, [], inherited, turn.material).start
        offset, base, positions = history.run_boundaries(
            stored, candidate[:inherited], omitted
        )
        conversation = history.window(conversation, omitted)
    remote, failed = await remote_tools.discover(connections, app.settings)
    instructions = turn.instructions
    if failed:
        instructions += "\n以下 MCP 连接暂不可用，请在管理页面重新检测。" + "、".join(
            failed
        )
    turn = replace(
        turn,
        instructions=instructions,
        offset=offset,
        history_base=base,
        history_positions=positions,
        external=tuple(remote),
    )
    return turn, history.pack(conversation)
