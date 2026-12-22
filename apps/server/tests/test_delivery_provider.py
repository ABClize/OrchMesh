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
