"""Trusted host guidance for the exact built-in Skill bundles admitted to a task."""

from functools import cache

from pydantic_ai_harness.skills import SkillDefinition
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Skill
from .builtin_skills import packaged_definition


async def _trusted(session: AsyncSession, binding: dict, name: str) -> bool:
    """A matching name or a copied draft never promotes user text to instructions."""
    if (
        binding.get("kind", "published") != "published"
        or binding.get("name", name) != name
    ):
        return False
    source = packaged_definition(name, binding["revision"])
    if not source or not source.get("content", "").strip():
        return False
    row = await session.get(Skill, binding["id"])
    return bool(row and row.builtin and row.enabled and row.name == name)


async def trusted_creators(
    session: AsyncSession, bindings: list[dict]
) -> dict[str, str]:
    return {
        b["name"]: b["revision"]
        for b in bindings
        if await _trusted(session, b, b["name"])
    }


@cache
def creator_guide(revision: str) -> str:
    # Parsed by Skills.load when packaging (see skills.parse_bundle). Use the
    # application copy, never a mutable directory, draft or conversation text.
    source = packaged_definition("agent-creator", revision)
    if source is None:
        raise ValueError("Missing creator revision")
    return SkillDefinition(
        name=source["name"],
        description=source["description"],
        body=source["content"],
        ignored_behavioral_fields=(),
        path="/skills/agent-creator/SKILL.md",
    ).render()


async def skill_runtime_guidance(
    session: AsyncSession, bindings: list[dict]
) -> list[dict]:
    """Adapt known upstream workflows without changing their immutable resources."""
    for binding in bindings:
        if not await _trusted(session, binding, "skill-creator"):
            continue
        return [
            {
                "name": "skill-creator",
                "revision": binding["revision"],
                "resource_base": "/skills/skill-creator",
                "guidance": (
                    "以下是本平台对内置 skill-creator 原包的运行适配。"
                    "加载技能后，按需读取它的 references/ 和 agents/ 附属说明。"
                    "原包位于只读 /skills/skill-creator；"
                    "新技能、评测输入和输出写入 /workspace。"
                    "有执行权限时用 run_command 直接运行只读脚本，"
                    "无需复制整包或试写探测权限。"
                    "Python 命令使用 python3；模块脚本从技能根目录运行，"
                    "打包时明确指定 /workspace 下的输出目录，避免写入只读技能目录。"
                    "网页评审用 --static 生成 HTML，再用 present 交付，"
                    "不启动后台评审服务器。"
                ),
                "script_examples": {
                    "validate": (
                        "python3 /skills/skill-creator/scripts/quick_validate.py "
                        "/workspace/<skill-name>"
                    ),
                    "package": (
                        "cd /skills/skill-creator && python3 -m scripts.package_skill "
                        "/workspace/<skill-name> /workspace/dist"
                    ),
                    "aggregate": (
                        "cd /skills/skill-creator && "
                        "python3 -m scripts.aggregate_benchmark "
                        "/workspace/<iteration> --skill-name <skill-name>"
                    ),
                    "review": (
                        "python3 /skills/skill-creator/eval-viewer/generate_review.py "
                        "/workspace/<iteration> --static /workspace/review.html"
                    ),
                },
                "authoring": (
                    "若当前工具包含 save_skill_draft，写好完整技能目录后调用它，"
                    "由平台校验并保存本人私有草稿；核对返回的 draft_id。"
                    "无需先打成 .skill 包才能保存草稿，脚本快速检查也不替代平台校验。"
                    "只有需要下载包时再打包并 present。"
                    "没有保存草稿工具时，交付文件并说明范围；"
                    "保存草稿不发布，审核提交由用户在界面发起。"
                ),
                "evaluation": (
                    "run_eval.py、improve_description.py、run_loop.py 依赖 "
                    "Claude Code 的 claude -p、认证和 .claude/commands，"
                    "当前 OrchMesh 未提供这套运行条件；"
                    "不要为它们安装或启动另一套 Agent。"
                    "可以在当前任务内实际执行适用的样例并记录结果。"
                    "平台委派使用目标智能体已绑定的版本，"
                    "传入技能目录路径不会把临时技能注册到另一个智能体，"
                    "也不共享当前任务的工作区。"
                    "没有独立对照运行时，不声称完成触发率优化或 with/without 对照评测，"
                    "不编造耗时、token 或通过率。"
                ),
            }
        ]
    return []
