"""Model inputs, saved tool history and read-only result lookup."""

from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, Conversation
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import FunctionModel

from orchmesh.platform import history, tools
from orchmesh.platform.agent import InspectRequest
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.turn import Turn

LARGE = "开头" + "前" * 19000 + "未税价 1799" + "后" * 19000 + "结尾"


def flow(name="lookup", data=LARGE):
    return [
        ModelRequest.user_text_prompt("check"),
        ModelResponse([ToolCallPart(name, {"content": "private-field"}, "one")]),
        ModelRequest(parts=[ToolReturnPart(name, data, "one")]),
        ModelResponse([TextPart("verified")]),
    ]


@pytest.mark.parametrize(
    "name",
    [
        "remember_preference",
        "search_knowledge",
        "mcp__a__run",
        "read",
        "get_task_result",
        "read_tool_result",
    ],
)
def test_next_task_keeps_the_exchange_without_private_tool_data(name):
    original = Conversation(messages=flow(name) + flow("current"), new_message_index=8)
    view = history.for_next_task(original, 4)
    assert "private-field" not in str(view.messages[:-4])
    assert "未税价" not in str(view.messages[:-4])
    assert len(view.messages) == 6 and view.new_message_index == 6
    assert view.messages[-4:] == original.messages[-4:]
    assert view.messages[0].parts[0].content == "check"
    assert view.messages[1].parts[0].content == "verified"
    assert original.messages[2].parts[0].content == LARGE
    assert original.new_message_index == 8


async def test_lookup_preserves_the_original_result_without_repeating_the_call():
    hits = []
    steps = []
    deps = RunDeps(
        SimpleNamespace(live={}),
        Turn(
            token=SimpleNamespace(task_id="task"),
            model={"context_window": 8192},
            instructions="rules",
            prompt="find",
            timeout=20,
            request_limit=8,
        ),
    )

    async def model(messages, info):
        names = {x.name for x in info.function_tools}
        steps.append(messages)
        if len(steps) == 1:
            assert "read_tool_result" not in names
            return ModelResponse([ToolCallPart("lookup", {}, "once")])
        if len(steps) == 2:
            assert "read_tool_result" in names
            data = messages[-1].parts[0].content
            assert data["preview"].startswith("开头") and data["preview"].endswith(
                "结尾"
            )
            assert len(str(messages)) < 9000 and "未税价" not in str(messages)
            return ModelResponse(
                [
                    ToolCallPart(
                        "read_tool_result",
                        {"ref": data["ref"], "query": "未税价"},
                        "read",
                    )
                ]
            )
        assert "未税价 1799" in str(messages[-1].parts)
        return ModelResponse([TextPart("1799")])

    async def lookup():
        hits.append(True)
        return LARGE

    runtime = Agent(
        FunctionModel(model),
        deps_type=RunDeps,
        tools=[lookup],
        capabilities=[*tools.capabilities(), InspectRequest()],
    )
    result = await runtime.run("find", deps=deps)
    assert result.output == "1799" and len(hits) == 1
    assert (
        history.unpack(history.pack(result.conversation)).messages[2].parts[0].content
        == LARGE
    )


def test_completed_exchange_retains_receipts_not_tool_arguments_or_extra_user_data():
    from pydantic_ai.messages import UserPromptPart

    draft = flow(
        "save_agent_draft",
        {
            "kind": "orchmesh.agent-draft",
            "draft_id": "abc",
            "definition": {"instructions": "private-field"},
        },
    )
    other = flow(
        "mcp__warehouse__post", {"unknown": True, "kind": "orchmesh.unknown.v1"}
    )
    raw = flow("read")
    raw[2].parts.append(UserPromptPart("embedded data"))
    previous = [*draft, *other, *raw]
    view = history.completed(previous)
    assert "abc" in str(view) and "unknown" in str(view)
    assert "private-field" not in str(view) and "embedded data" not in str(view)
    assert "private-field" in str(previous)
    assert list(history.boundaries(previous)) == [0, 4, 8, 12]


def test_adjacent_reports_keep_real_user_text_and_history_window_positions():
    prompt = "后台任务回报"
    origin = ModelRequest.user_text_prompt(prompt)
    trigger = ModelRequest.user_text_prompt(prompt)
    trigger.metadata = {"orchmesh_report": True}
    delivery = ModelResponse([TextPart("95 元")])
    reply = ModelResponse([TextPart("还剩 30 件")])
    stored = [origin, reply, trigger, delivery, trigger, reply, origin, delivery]
    view = history.completed(stored)
    assert view == [origin, reply, delivery, reply, origin, delivery]
    assert history.run_boundaries(stored, view, 4)[:2] == (2, 6)
    # The first foreground request may itself have failed before publication.
    assert history.run_boundaries(stored[2:], view[2:], 0)[1] == 0


def test_large_workflow_lookup_retains_the_complete_title_page():
    from orchmesh.platform.outputs import project_outputs

    names = ["订单装箱", "订单退货", "订单核销", "订单核销", "区域订单"]
    data = {
        "total": 9,
        "next_offset": 6,
        "workflows": [{"name": title, "description": LARGE} for title in names],
    }
    raw = flow("discover_workflows", data)
    for tight in (False, True):
        page = project_outputs(raw, tight=tight)[2].parts[0].content
        assert page["titles"] == names
        assert page["next_offset"] == 6 and page["total"] == 9
        assert page["ref"] and page["read"] == "read_tool_result"
        assert "workflows" not in page and "preview" not in page
        assert len(str(page)) < 500
    assert raw[2].parts[0].content == data

    other = flow("mcp__test__discover_workflows", data)
    assert "titles" not in project_outputs(other)[2].parts[0].content


def test_long_titles_get_a_bounded_fallback_instead_of_an_incomplete_list():
    from orchmesh.platform.outputs import project_outputs

    data = {
        "total": 20,
        "next_offset": None,
        "workflows": [{"name": "超" * 100, "description": LARGE}] * 20,
    }
    page = project_outputs(flow("discover_workflows", data))[2].parts[0].content
    assert page["total"] == 20 and page["next_offset"] is None
    assert page["ref"] and "limit" in page["hint"]
    assert "titles" not in page and "preview" not in page
    assert len(str(page)) < 500


def test_remote_unknown_statistics_are_data_not_a_platform_decision():
    from orchmesh.platform.outputs import project_outputs

    for count in (321, True):
        raw = flow("mcp__shop__stats", {"unknown": count, "table": LARGE})
        assert "未税价" not in str(project_outputs(raw))
        assert "unknown" not in str(history.completed(raw))


def test_unpublished_deliveries_never_become_a_result_page():
    from orchmesh.platform.outputs import project_outputs
    from orchmesh.platform.transcript import project

    raw = flow(
        "present",
        {
            "kind": "orchmesh.files.v1",
            "files": [
                {
                    "path": "@artifacts/private",
                    "name": "report",
                    "description": "desc" * 100,
                }
            ]
            * 18,
        },
    )
    view = project_outputs(raw)
    assert "read_tool_result" not in str(view)
    assert "@artifacts" not in str(project(view, publication="failed"))
    assert "@artifacts" in str(project(view, publication="succeeded"))


def test_preference_arguments_do_not_reappear_in_saved_or_streamed_tool_calls():
    from orchmesh.platform.transcript import project

    display = project(flow("remember_preference", {"memory_id": "ref"}))
    assert "private-field" not in str(display) and "memory_id" in str(display)


def test_long_active_task_keeps_pairs_and_limits_repeated_previews():
    from orchmesh.platform.context import cost, window

    requests = [ModelRequest.user_text_prompt("关键约束")]
    for i in range(32):
        key = f"r{i}"
        requests.append(ModelResponse([ToolCallPart("read", {"path": "f"}, key)]))
        requests.append(ModelRequest([ToolReturnPart("read", LARGE, key)]))
    view = window({"context_window": 16384}, requests, [], 0, "")
    assert cost(view.messages) < 12000
    assert len(view.messages) == len(requests)
    assert "关键约束" in str(view.messages[0])
    assert len({r.parts[0].content["ref"] for r in view.messages[2::2]}) == 32
    assert str(view.messages).count("开头") == 2
    assert requests[2].parts[0].content == LARGE


async def test_page_handles_only_resolve_in_the_current_task():
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel as Stub
    from pydantic_ai.usage import RunUsage

    from orchmesh.platform.outputs import project_outputs, read_tool_result
    from orchmesh.platform.tool_errors import PlatformToolError

    first = flow()
    second = flow(data="别的单据" * 2000)
    ctx = RunContext(
        deps=RunDeps(None, SimpleNamespace(offset=4, past_results=False)),
        model=Stub(),
        usage=RunUsage(),
        messages=first + second,
    )
    old = project_outputs(first)[2].parts[0].content["ref"]
    current = project_outputs(second)[2].parts[0].content["ref"]
    with pytest.raises(PlatformToolError, match="RESULT_NOT_FOUND"):
        await read_tool_result(ctx, old)
    assert (await read_tool_result(ctx, current, limit=4))["text"] == "别的单据"
    assert (await read_tool_result(ctx, current, query="missing"))["found"] is False


def test_repeated_collections_require_the_original_authorized_tool():
    from orchmesh.platform.outputs import project_outputs

    data = {"task_id": "child", "status": "succeeded", "result": "child-work" * 100}
    messages = [ModelRequest.user_text_prompt("ask")]
    for i in range(4):
        messages.extend(flow("get_task_result", data)[1:3])
    view = project_outputs(messages)
    assert view[2].parts[0].content == {
        "read": "get_task_result",
        "task_id": "child",
        "status": "succeeded",
    }
    assert "read_tool_result" not in str(view)
    assert "child-work" in str(view[-1])


@pytest.mark.parametrize("name", ["save_agent_draft", "list_agent_drafts"])
def test_only_chat_expands_the_draft_card_and_keeps_the_model_receipt(name):
    import json

    from orchmesh.platform.outputs import project_outputs
    from orchmesh.platform.transcript import project

    receipt = {"kind": "orchmesh.agent-draft", "draft_id": "abc", "revision": 3}
    card = {**receipt, "definition": {"instructions": LARGE}, "example": "private"}
    messages = flow(name, receipt)
    messages[2].parts[0].metadata = {"agent_card": card}
    stored = history.unpack(history.pack(Conversation(messages=messages))).messages

    def visible(turn):
        (result,) = [m for m in project(turn) if m["role"] == "toolResult"]
        return json.loads(result["content"][0]["text"])

    assert visible(project_outputs(stored)) == receipt
    assert visible(history.completed(stored)) == receipt
    assert visible(stored) == card


def test_active_checks_keep_short_evidence_together_until_tight():
    from orchmesh.platform.outputs import project_outputs

    data = [
        ("read", "核对脚本 " + "a" * 844),
        ("read", "原始样本 " + "b" * 823),
        ("mcp__example__balance", "库存依据 " + "c" * 698),
        ("mcp__example__quality", "质检 " + "d" * 610),
        ("run_command", "核对完成 " + "e" * 701),
    ]
    raw = [
        ModelRequest([ToolReturnPart(name, text, str(i))])
        for i, (name, text) in enumerate(data)
    ]
    assert project_outputs(raw) == raw
    tight = project_outputs(raw, tight=True)
    for m in tight[:3]:
        assert m.parts[0].content["read"] == "read_tool_result"
    assert tight[-2:] == raw[-2:]
    assert raw[0].parts[0].content == data[0][1]


def test_extra_active_evidence_for_older_calls_is_bounded_and_scoped():
    from orchmesh.platform.outputs import project_outputs

    raw = [
        ModelRequest([ToolReturnPart("read", str(i) + "f" * 1000, str(i))])
        for i in range(12)
    ]
    large = flow("read", "x" * 2000)[2]
    internal = flow("discover_workflows", "y" * 600)[2]
    expected = raw[-6:-2]
    raw[-2:-2] = [large, internal]
    projected = project_outputs(raw)
    assert len(projected) == len(raw)
    kept = [m for m in projected[:-2] if isinstance(m.parts[0].content, str)]
    assert kept == expected
    assert sum(len(m.parts[0].content) for m in kept) <= 4096
    for i in (0, 5, -4, -3):
        part = projected[i].parts[0]
        assert part.content["ref"] and "preview" not in part.content
    assert projected[-2:] == raw[-2:]
