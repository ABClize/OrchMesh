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
        elif group == "authoring":
            if "agent-creator" not in turn.creators:
                return None
            guide = creator_guide(turn.creators["agent-creator"])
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
            "",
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
            "查看已有分工，查找已发布的智能体，委派、加入和领取结果。",
            "委派前先用 list_agent_tasks，看完分工再决定。"
            "按 next_tool 操作，空值只看进度。"
            "assigned 为真且仍获授权可直接用 get_task_result 领取。"
            "can_reuse 为真且范围、交付要求一致时，先用 reuse_agent_task 加入再领取。"
            "用 discover_agents 查助手，start_agent_task 委派。默认独立，"
            "所有已发布助手均可使用，shareable 仅控制任务复用。"
            "仅在缺少必要业务信息时提问，不重复索要私有答复或让用户查内部编号。"
            "仅允许复用和分享全部成果时填 share_as。"
            "独立复核须另行委派，在 task 写明另取新证据，不填 share_as，不复用旧结果。"
            "按用户交付要求选 delivery。分析、撰写或文字结论用 report，"
            "保留数字或凭证编号也适用。文件或原文用 original。"
            "仅当确需且来源能提供按字段校验的 JSON 用 structured。"
            "结构化时按用户的字段名和规则传 result_schema。"
            "只传必要的 input_ids。对话文件仅可转交标有 can_delegate=true 的文件，"
            "不得将其他文件原文、文件名或内容写入委派说明、共享标题或另存后转交。"
            "标有 private_to_caller 的结果只沿原委派链返回，不得转发给其他协作者。"
            "get_task_result 自动等待并领取，可直接传 line、query 或 json_path。"
            "只需多项进度时用 wait_for_tasks。",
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
