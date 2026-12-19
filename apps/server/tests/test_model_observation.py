"""Only typed, public content and valid request timing cross the API."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.usage import RequestUsage

from orchmesh.platform.observation import public_event
from orchmesh.platform.transcript import events, project


def test_model_times_follow_recorded_request_and_duration_without_exposing_reasoning():
    start = datetime(2026, 12, 20, tzinfo=UTC)
    t = int(start.timestamp() * 1000)
    task = SimpleNamespace(
        id="proof",
        created_at=start,
        finished_at=start + timedelta(seconds=2),
        status="succeeded",
    )
    messages = project(
        [
            ModelRequest.user_text_prompt(
                "prompt", instructions="private instructions"
            ),
            ModelResponse(
                [ThinkingPart("private reasoning"), TextPart("hello")],
                request_timestamp=start + timedelta(milliseconds=20),
                timestamp=start + timedelta(milliseconds=300),
                duration=timedelta(milliseconds=500),
                usage=RequestUsage(input_tokens=4, output_tokens=2),
                finish_reason="stop",
                provider_details={"raw": "private envelope"},
                metadata={"orchmesh_visible": t + 100, "other": "private credential"},
            ),
        ]
    )
    raw = events(task, messages)
    assert not any("private" in str(row) for row in [messages, raw])
    assert next(e["time"] for e in raw if e["type"] == "step/start") == t + 20
    reply = public_event(
        task.id, next(e for e in raw if e["type"] == "assistant/message")
    )
    assert reply.time == t + 520 and reply.data["timing"] == {
        "finishReason": "stop",
        "firstTokenTime": t + 100,
    }
    assert reply.data["usage"] == {"inputTokens": 4, "outputTokens": 2}


def test_tool_calls_and_answers_exclude_provider_metadata():
    entries = project(
        [
            ModelResponse(
                [
                    ToolCallPart(
                        "ask_user_question", {"questions": [{"header": "city"}]}, "what"
                    )
                ]
            ),
            ModelRequest(
                [
                    ToolReturnPart(
                        "ask_user_question",
                        {"city": ["Shanghai"]},
                        "what",
                        metadata={"secret": "private"},
                    )
                ]
            ),
        ]
    )
    assert entries[0]["content"][0]["arguments"]["questions"][0]["id"] == "city"
    assert entries[1]["toolCallId"] == "what" and "Shanghai" in str(entries[1])
    assert "private" not in str(entries)


def test_timing_projection_rejects_diagnostic_and_nonfinite_fields():
    for value in (True, "123", float("nan"), float("inf"), None):
        event = public_event(
            "task",
            {
                "seq": 1,
                "time": 1,
                "type": "assistant/attempt",
                "data": {
                    "timing": {"firstTokenTime": value, "secret": "credential"},
                    "stream": [{"private": "credential"}],
                },
            },
        )
        assert event is not None
        assert event.data == {"timing": {"firstTokenTime": None}}
    projected = public_event(
        "task",
        {
            "seq": 1,
            "time": 1,
            "type": "assistant/attempt",
            "data": {
                "timing": {
                    "firstTokenTime": None,
                    "finishReason": "aborted",
                    "failure": {"message": "credential"},
                }
            },
        },
    )
    assert projected is not None
    assert projected.data == {
        "timing": {"firstTokenTime": None, "finishReason": "aborted"}
    }
