"""Limit only the provider request. Keep the official append-only log intact."""

import json

from pydantic_ai.messages import ModelMessage, ModelRequest, UserPromptPart
from pydantic_ai.tools import ToolDefinition
from pydantic_ai_harness.compaction import estimate_token_count


class InputTooLarge(ValueError):
    """This task alone cannot fit without dropping required input."""


def fit_history(
    model: dict,
    messages: list[ModelMessage],
    tools: list[ToolDefinition],
    inherited: int,
) -> int:
    """Select a suffix at a user boundary, with room for output and provider framing."""
    window = model.get("context_window") or 65536
    output = model.get("max_output_tokens") or min(window // 5, 8192)
    # Estimate only definitions actually sent, never the entire MCP catalog.
    schemas = [(t.name, t.description, t.parameters_json_schema) for t in tools]
    encoded = json.dumps(schemas, ensure_ascii=False, default=str)
    schema_tokens = estimate_token_count([ModelRequest.user_text_prompt(encoded)])
    budget = (window - output) * 9 // 10 - schema_tokens

    def fits(start: int) -> bool:
        tail = messages[start:]
        # This estimator measures the selected messages + current instructions.
        # Provider usage for a previous request describes a different prefix.
        return estimate_token_count(tail) + 8 * len(tail) <= budget

    if fits(0):
        return 0
    # Preserve the current task even when it spans several calls and pauses.
    # No cut between a tool request and its result is legal.
    starts = [
        i
        for i, m in enumerate(messages)
        if 0 < i <= inherited
        and isinstance(m, ModelRequest)
        and m.parts
        and isinstance(m.parts[0], UserPromptPart)
    ]
    if not starts or not fits(starts[-1]):
        raise InputTooLarge
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if fits(starts[mid]):
            hi = mid
        else:
            lo = mid + 1
    return starts[lo]
