"""Read the built-in creator. Scripted model, synthetic tool, no external I/O."""

import asyncio
import base64
from pathlib import Path
from tempfile import TemporaryDirectory

from orchmesh.platform.builtin_skills import bundles
from orchmesh.platform.skills import parse_bundle
from pydantic_ai import Agent, Capability, models
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.workspaces import LocalWorkspaceBackend
from pydantic_ai_harness import Skills

KEY = "agent-creator"
MARK = "只按未税价核对"
CONTENT = "一次性的任务直接完成"


def propose_draft(title: str) -> str:
    """Return an example only."""
    return title


async def check() -> None:
    bundle = bundles()[KEY]
    doc = base64.b64decode(bundle["files"]["SKILL.md"])
    meta = await parse_bundle(doc)
    assert meta == bundle["definition"]
    assert CONTENT in meta["content"]
    print("PASS platform parse_bundle + Skills.load matches built-in v8")
    captured: list[tuple[set[str], str]] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        names = {d.name for d in info.function_tools}
        # FunctionModel receives instruction changes as parts in the history.
        parts = "\n".join(str(part) for m in messages for part in m.parts)
        captured.append((names, (info.instructions or "") + parts))
        if len(captured) == 1:
            assert "load_capability" in names
            return ModelResponse(
                parts=[ToolCallPart("load_capability", {"id": KEY}, "init")]
            )
        return ModelResponse(parts=[TextPart("done")])

    with TemporaryDirectory() as root:
        package = Path(root) / KEY
        package.mkdir()
        (package / "SKILL.md").write_bytes(doc)
        cap = Skills(".", workspace=LocalWorkspaceBackend(root))
        skill = (await cap.load()).skills[0]
        assert skill.body == meta["content"]
        runtime = Agent(FunctionModel(respond), capabilities=[cap])
        await runtime.run("帮我创建一个智能体")
        assert len(captured) == 2
        assert KEY in captured[0][1] and CONTENT not in captured[0][1]
        assert CONTENT in captured[1][1]
        assert not any("save_agent_draft" in names for names, _ in captured)
        print("PASS Skills loads instructions only", [sorted(n) for n, _ in captured])

    def from_database(key: str, body: str):
        return Agent(
            FunctionModel(respond),
            capabilities=[
                Capability(
                    id=key,
                    description=meta["description"],
                    instructions=body,
                    tools=[propose_draft],
                    defer_loading=True,
                )
            ],
        )

    captured.clear()
    first = await from_database(KEY, meta["content"]).run("创建草稿")
    assert len(captured) == 2
    assert "propose_draft" not in captured[0][0] and CONTENT not in captured[0][1]
    assert "propose_draft" in captured[1][0] and CONTENT in captured[1][1]
    print(
        "PASS Capability defers instructions + tool", [sorted(n) for n, _ in captured]
    )
    for label, key in (("same-id", KEY), ("new-id", KEY + "-next")):
        await from_database(key, MARK).run("继续", message_history=first.all_messages())
        names, context = captured[-1]
        assert ("propose_draft" in names) == (key == KEY)
        assert (MARK in context) == (key == KEY)
        assert CONTENT in context
        print(
            label,
            "loaded",
            "propose_draft" in names,
            "old rule",
            CONTENT in context,
            "new rule",
            MARK in context,
        )
    await Agent(FunctionModel(respond)).run(
        "普通任务", message_history=first.all_messages()
    )
    assert "propose_draft" not in captured[-1][0]
    assert CONTENT in captured[-1][1]
    print("PASS no tool inherited without registration")


if __name__ == "__main__":
    with models.override_allow_model_requests(False):
        asyncio.run(check())
