"""Exercise the wire request for a child whose only final output is a tool."""

import json

import httpx2
import pytest
from pydantic import SecretStr
from pydantic_ai import Agent, DeferredToolRequests, ToolOutput

from orchmesh.config import ModelProfile
from orchmesh.models import resolve_provider


def deliver_result(ref: str) -> str:
    return ref


@pytest.mark.parametrize(
    "model_id,format_,reasoning,choice",
    [
        ("deepseek-flash", "deepseek", "off", "required"),
        ("deepseek-flash", "deepseek", "default", "auto"),
        ("deepseek-flash", "deepseek", "high", "auto"),
        ("deepseek-v4.1-flash", "deepseek", "default", "auto"),
        ("deepseek-reasoner", "deepseek", "default", "auto"),
        ("deepseek-chat", "deepseek", "default", "required"),
        ("other-model", None, "default", "required"),
    ],
)
async def test_tool_output_respects_provider_thinking(
    model_id, format_, reasoning, choice
):
    profile = ModelProfile(
        key="test",
        name="Test",
        id=model_id,
        base_url="https://provider.invalid/v1",
        api_key=SecretStr("placeholder"),
        thinking_format=format_,
    )
    requests = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(json.loads(request.content))
        call = {
            "id": "call",
            "type": "function",
            "function": {"name": "deliver_result", "arguments": '{"ref":"ok"}'},
        }
        return httpx2.Response(
            200,
            json={
                "id": "response",
                "model": model_id,
                "object": "chat.completion",
                "created": 1,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "tool_calls": [call]},
                        "finish_reason": "tool_calls",
                    }
                ],
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        agent = Agent(resolve_provider(client, profile, reasoning))
        result = await agent.run(
            "Deliver",
            output_type=[
                ToolOutput(deliver_result, name="deliver_result"),
                DeferredToolRequests,
            ],
        )
    assert result.output == "ok"
    (request,) = requests
    assert request["tool_choice"] == choice
    assert [tool["function"]["name"] for tool in request["tools"]] == ["deliver_result"]


@pytest.mark.parametrize(
    "endpoint,model_id,effort,expected",
    [
        (
            "ws-demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
            "qwen4-max",
            "xhigh",
            {"enable_thinking": True, "reasoning_effort": "xhigh"},
        ),
        (
            "dashscope.aliyuncs.com/compatible-mode/v1",
            "qwen4-max",
            "off",
            {"enable_thinking": False},
        ),
        ("api.moonshot.cn/v1", "kimi-k2.5", "off", {"thinking": {"type": "disabled"}}),
        ("api.moonshot.ai/v1", "kimi-k3", "max", {"reasoning_effort": "max"}),
        (
            "open.bigmodel.cn/api/paas/v4",
            "glm-4.7",
            "high",
            {"thinking": {"type": "enabled", "clear_thinking": False}},
        ),
        (
            "api.deepseek.com",
            "deepseek-v4-pro",
            "max",
            {"thinking": {"type": "enabled"}, "reasoning_effort": "max"},
        ),
        ("api.minimax.io/v1", "MiniMax-M4", "high", {"reasoning_effort": "high"}),
        (
            "generativelanguage.googleapis.com/v1beta/openai",
            "gemini-3-pro",
            "default",
            {},
        ),
    ],
)
async def test_chat_tool_continuation_uses_vendor_fields(
    endpoint, model_id, effort, expected
):
    profile = ModelProfile(
        key="chat",
        name="Test",
        id=model_id,
        base_url=f"https://{endpoint}",
        # Older installations used "openai" as a protocol label.
        provider="openai" if endpoint == "api.deepseek.com" else "project",
        api_key=SecretStr("test-key"),
    )
    bodies = []

    def respond(request):
        assert str(request.url) == profile.base_url + "/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        bodies.append(json.loads(request.content))
        message = {"role": "assistant", "content": "done"}
        if len(bodies) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": "{}"},
                    }
                ],
            }
            if model_id.startswith("gemini"):
                message["tool_calls"][0]["extra_content"] = {
                    "google": {"thought_signature": "signed-test-field"}
                }
            elif effort != "off":
                message["reasoning_content"] = "opaque-test-field"
        return httpx2.Response(
            200,
            json={
                "id": "response",
                "model": model_id,
                "created": 1,
                "object": "chat.completion",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if len(bodies) == 1 else "stop",
                    }
                ],
            },
        )

    def lookup() -> str:
        return "found"

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        agent = Agent(resolve_provider(client, profile, effort), tools=[lookup])
        assert (await agent.run("Check")).output == "done"
    first, followup = bodies
    for body in (first, followup):
        assert {
            k: body[k]
            for k in ("enable_thinking", "thinking", "reasoning_effort")
            if k in body
        } == expected
    answer, tool = followup["messages"][-2:]
    assert tool["tool_call_id"] == "call" and tool["content"] == "found"
    if model_id.startswith("gemini"):
        extra = answer["tool_calls"][0]["extra_content"]
        assert extra["google"]["thought_signature"] == "signed-test-field"
    elif effort != "off":
        assert answer["reasoning_content"] == "opaque-test-field"
        assert not answer.get("content")


@pytest.mark.parametrize("protocol", ["anthropic-messages", "openai-responses"])
async def test_native_protocols_use_one_version_prefix_and_explicit_key(protocol):
    claude = protocol == "anthropic-messages"
    profile = ModelProfile(
        key="native",
        name="Test",
        id="claude-sonnet-4-6" if claude else "gpt-5.5-pro",
        base_url="https://api.anthropic.com/v1/"
        if claude
        else "https://api.openai.com/v1",
        api_key=SecretStr("test-only"),
        api=protocol,
    )

    def respond(req):
        assert req.headers["authorization"] == "Bearer test-only"
        body = json.loads(req.content)
        assert body["model"] == profile.id
        if claude:
            assert str(req.url) == "https://api.anthropic.com/v1/messages"
            assert req.headers["anthropic-version"] and body["messages"]
            assert body["stream"] and body["thinking"]["type"] == "adaptive"
            message = dict(
                type="message",
                role="assistant",
                model=profile.id,
                id="msg_01",
                content=[],
                usage={"input_tokens": 2, "output_tokens": 0},
            )
            events = [
                dict(type="message_start", message=message),
                dict(
                    type="content_block_start",
                    index=0,
                    content_block={"type": "text", "text": ""},
                ),
                dict(
                    type="content_block_delta",
                    index=0,
                    delta={"type": "text_delta", "text": "ok"},
                ),
                dict(type="content_block_stop", index=0),
                dict(
                    type="message_delta",
                    delta={"stop_reason": "end_turn"},
                    usage={"output_tokens": 1},
                ),
                dict(type="message_stop"),
            ]
            stream = "".join(
                f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events
            )
            return httpx2.Response(
                200, headers={"Content-Type": "text/event-stream"}, text=stream
            )
        assert str(req.url) == "https://api.openai.com/v1/responses"
        assert body["reasoning"]["effort"] == "high" and body["input"]
        return httpx2.Response(
            200,
            json={
                "id": "resp_01",
                "object": "response",
                "created_at": 1,
                "model": profile.id,
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "id": "msg_01",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": "ok", "annotations": []}
                        ],
                    }
                ],
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        result = await Agent(resolve_provider(client, profile, "high")).run("Hi")
        assert result.output == "ok"
