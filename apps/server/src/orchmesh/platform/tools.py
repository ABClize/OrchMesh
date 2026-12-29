"""Assemble only the permitted functions for a recorded turn. No I/O here."""

from functools import lru_cache
from typing import Literal, Never

from fastapi import HTTPException
from pydantic import ValidationError
from pydantic_ai import ModelRetry, RunContext, Tool, ToolFailed
from pydantic_ai.capabilities import (
    AbstractCapability,
    Capability,
    DynamicCapability,
    ToolSearch,
)
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset, WrapperToolset

from . import (
    author_tools,
    collaboration_tools,
    outputs,
    personal_tools,
    recall,
    remote_tools,
    web_tools,
    workspace_tools,
)
from .dependencies import RunDeps
from .skill_runtime import creator_guide
from .tool_errors import PlatformToolError, tool_error_message, validation_message
from .turn import BuiltinTools

Group = Literal["basic", "authoring", "skill_authoring", "workspace", "collaboration"]


@lru_cache(maxsize=128)
def functions(group: Group, allowed: BuiltinTools) -> tuple[Tool[RunDeps], ...]:
    """Compile local signatures only. Never cache a task, server or RunContext."""
    tools = FunctionToolset[RunDeps](sequential=True)
    match group:
        case "basic":
            if allowed.background:
                tools.add_function(collaboration_tools.start_background_task)
                tools.add_function(collaboration_tools.discover_workflows)
                tools.add_function(collaboration_tools.start_background_workflow)
                tools.add_function(collaboration_tools.list_background_tasks)
                tools.add_function(collaboration_tools.answer_background_question)
                tools.add_function(collaboration_tools.send_background_message)
            if allowed.knowledge:
                tools.add_function(personal_tools.search_knowledge)
            if allowed.memory:
                tools.add_function(personal_tools.remember_preference)
            if allowed.execution or allowed.has_skills:
                tools.add_function(workspace_tools.read)
            if allowed.web:
                web_tools.register(tools, search=allowed.search)
        case "collaboration" if allowed.collaboration:
            collaboration_tools.register(tools)
        case "authoring" if allowed.agent_author:
            author_tools.register(tools)
        case "skill_authoring" if allowed.skill_author:
            tools.add_function(author_tools.save_skill_draft)
        case "workspace" if allowed.execution or allowed.has_skills:
            workspace_tools.register(tools, execution=allowed.execution)
    return tuple(tools.tools.values())


class ToolErrors(WrapperToolset[RunDeps]):
    """Map domain failures inside the DBOS step, before it records the outcome."""

    async def call_tool(self, name, tool_args, ctx, tool):
        try:
            return await super().call_tool(name, tool_args, ctx, tool)
        except PlatformToolError as exc:
            raise ToolFailed(tool_error_message(exc)) from None
        except HTTPException as exc:
            raise ToolFailed(
                f"HTTP {exc.status_code}，操作未获许可或资源不可用。"
            ) from None
        except ValidationError:
            # The function has already started. Never invite a repeat of a
            # possible write for an internal model/response validation failure.
            raise RuntimeError("Invalid internal tool data") from None


def available(ctx: RunContext[RunDeps]) -> ToolErrors:
    turn = ctx.deps.turn
    basic = FunctionToolset[RunDeps](functions("basic", turn.builtin), id="basic")
    basic.add_function(
        outputs.read_tool_result, prepare=outputs.offer_result_reader, sequential=True
    )
    if turn.builtin.recall:
        basic.add_function(recall.search_history, sequential=True)
    for spec in turn.external:
        basic.add_tool(remote_tools.tool(spec))
    return ToolErrors(basic)


def _deferred(group: Group, description: str, instructions: str):
    def select(ctx: RunContext[RunDeps]):
        turn = ctx.deps.turn
        local = functions(group, turn.builtin)
        if not local:
            return None
        label, guide = description, instructions
        if group == "workspace" and not turn.builtin.execution:
            label = "查找已绑定技能的文件和内容。"
            guide = "只能在 /skills/技能名 下使用 glob 和 grep。"
        elif group == "collaboration" and turn.builtin.background:
            label = "查找可派到后台的已发布助手，或处理本轮必须等待的子任务。"
            guide = (
                "后台工作用 discover_agents 找助手，将 agent_id 交给 "
                "start_background_task 后即回复。后台问题和结果会自动回来。"
                "start_agent_task 会阻塞当前回复，不能用于后台工作。\n"
                "以下规则仅用于本轮必须等到结果才能完成的子任务。\n" + guide
            )
        elif group == "authoring":
            if "agent-creator" not in turn.creators:
                return None
            guide = (
                instructions + "\n\n" + creator_guide(turn.creators["agent-creator"])
            )
        elif group == "skill_authoring" and "skill-creator" not in turn.creators:
            return None

        return Capability(
            id=group,
            description=label,
            instructions=guide,
            defer_loading=True,
            toolsets=[ToolErrors(FunctionToolset[RunDeps](local, id=group))],
        )

    return DynamicCapability(select, id=group + "_source")


class ExplicitSelection(AbstractCapability[RunDeps]):
    async def before_run(self, ctx):
        for group in ctx.deps.turn.preload:
            ctx.load_capability(group)


def capabilities() -> list[AbstractCapability[RunDeps]]:
    return [
        Capability(
            id="basic",
            toolsets=[DynamicToolset(available, per_run_step=False, id="catalog")],
        ),
        ToolSearch(
            strategy=remote_tools.search_catalog,
            tool_description="查找已授权的 MCP 工具。用简短关键词，可换英文重试。",
        ),
        _deferred(
            "authoring",
            "创建和修改助手、试运行和发布确认。含发布范围和任务复用说明。",
            "用户只想讨论时，直接回答问题。用户明确要创建助手，也说清楚了规则，"
            "就保存草稿，准备好试运行的样例。"
            "缺少必要的业务规则时，直接问用户。只有用户指定了资料来源，"
            "才为此查资料、读文件或运行命令。",
        ),
        _deferred(
            "skill_authoring",
            "创建或修改 Skill，保存私有草稿。",
            "先用 read 阅读 /skills/skill-creator/SKILL.md。/skills 只读，"
            "技能目录和输出放在 /workspace。使用 python3，网页评审用 --static。"
            "沙盒没有 Claude Code，子任务也不共享当前工作区。"
            "用 save_skill_draft 校验并存稿，核对 draft_id。提交审核由用户操作。",
        ),
        _deferred(
            "collaboration",
            "查看已有分工，查找已发布的助手，安排任务或加入已有任务，查看结果。",
            "先用 list_agent_tasks 看看谁在做什么。按 next_tool 的提示操作，"
            "它为空时只看进度。assigned 为真且仍有权限时，直接用 get_task_result。"
            "can_reuse 为真且任务范围和要求一致时，先用 reuse_agent_task 加入再取结果。"
            "\n需要本轮等待的子任务，用 discover_agents 找助手，"
            "再用 start_agent_task 创建。"
            "用户没指定版本就省略 version_id。"
            "只有任务允许复用、标题和全部成果都能分享时，才填 share_as。"
            "\n对方看不到这段对话。在 task 里用用户的原话说明关键要求，"
            "把已知情况和你的建议分开写。要对方独立评审时，只给问题和材料。"
            "独立复核要另开任务，请对方找新证据，不填 share_as，也不复用旧结果。"
            "\n按需要的结果选择 delivery。分析、撰写或文字结论用 report，"
            "文中有数字或凭证编号也一样。文件或原文用 original。"
            "只有需要逐项检查 JSON 字段且来源能提供这种数据时，才用 structured，"
            "并把用户要求的字段名和规则写进 result_schema。"
            "\ninput_ids 只填任务需要且标有 can_delegate=true 的文件 ID。"
            "其他文件的名称和内容都不能写进任务说明或共享标题，也不能另存后转交。"
            "标有 private_to_caller 的结果只能原路返回，不能转给其他助手。"
            "缺少必要的业务信息时再问用户。别重复询问用户私下回答过的问题，"
            "也别让用户查内部编号。"
            "\n汇报进度时用助手名称和分工说明正在等谁。"
            "内部任务编号留在工具记录里，用户明确索要时再提供。"
            "\n只等进度用 wait_for_tasks，需要结果用 get_task_result。"
            "读完报告再判断下一步能不能做。发现还有工作没做完，先核对分工和工具返回的结果，"
            "确认没人处理且你有权安排，再请其他助手接手。"
            "用户要求原样转达时，核对完整原文，不加开场白、引用标记或解释。",
        ),
        _deferred(
            "workspace",
            "查找、修改文件，执行命令和交付成果。",
            "只写 /workspace，完成后用 present 提交文件。"
            "已保存的文件可在同一对话后续任务中继续使用。"
            "从 /inputs/文件ID/文件名 读取授权文件。不要假设可以联网或后台运行。",
        ),
        ExplicitSelection(),
        ArgumentFeedback(),
    ]


class ArgumentFeedback(AbstractCapability[RunDeps]):
    """DBOS dynamic tools validate typed input inside the execution step."""

    @staticmethod
    def _feedback(tool_def, error) -> Never:
        if isinstance(error, ValidationError):
            raise ModelRetry(
                validation_message(tool_def.parameters_json_schema, error)
            ) from None
        raise error

    async def on_tool_validate_error(self, ctx, *, call, tool_def, args, error):
        return self._feedback(tool_def, error)

    async def on_tool_execute_error(self, ctx, *, call, tool_def, args, error):
        return self._feedback(tool_def, error)
