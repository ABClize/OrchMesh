"""Project typed PA messages. Never expose raw provider requests or private metadata."""

import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from sqlalchemy import text

from ..storage import Task, now_utc, utc
from .history import completed, store
from .operations import UNKNOWN_RECEIPT
from .outputs import project_outputs


def milliseconds(stamp: datetime) -> int:
    return int(utc(stamp).timestamp() * 1000)


def user_message(task: Task) -> dict:
    return {
        "role": "user",
        "content": [{"type": "text", "text": task.prompt}],
        "timestamp": milliseconds(task.created_at),
    }


def arguments(part: ToolCallPart) -> dict:
    try:
        data = part.args_as_dict()
    except (TypeError, ValueError, AssertionError):
        return {}
    if part.tool_name == "ask_user_question" and isinstance(
        data.get("questions"), list
    ):
        return {
            **data,
            "questions": [
                {**q, "id": q.get("header")}
                for q in data["questions"]
                if isinstance(q, dict)
            ],
        }
    return data


class ChatTool(BaseModel):
    type: Literal["tool-call"] = "tool-call"
    toolCallId: str
    toolName: str
    args: dict[str, Any]
    result: str | None = Field(default=None, exclude_if=lambda value: value is None)
    isError: bool = False


def assistant_part(part) -> dict | ChatTool | None:
    if isinstance(part, TextPart):
        return {"type": "text", "text": part.content}
    if isinstance(part, ToolCallPart):
        return ChatTool(toolCallId=part.tool_call_id, toolName=part.tool_name, args={})
    return None


def successful_return(part: ToolReturnPart) -> bool:
    """A tool may return normally with a failure or an unconfirmed effect."""
    value = part.content
    return part.outcome == "success" and not (
        isinstance(value, dict)
        and bool(value.get("error") or value.get("unknown") or value.get("exit_code"))
    )


def result(part: ToolReturnPart | RetryPromptPart, publication: str | None) -> dict:
    invalid = isinstance(part, RetryPromptPart) or part.outcome == "retried"
    value: Any = "工具参数需要修正" if invalid else part.content
    failed = isinstance(part, RetryPromptPart) or not successful_return(part)
    unknown = False
    if (
        not failed
        and isinstance(part, ToolReturnPart)
        and part.tool_name in {"save_agent_draft", "list_agent_drafts"}
        and isinstance(part.metadata, dict)
        and isinstance(value, dict)
        and value.get("kind") == "orchmesh.agent-draft"
        and isinstance(part.metadata.get("agent_card"), dict)
    ):
        value = part.metadata["agent_card"]
    if isinstance(value, dict):
        unknown = value.get("kind") == UNKNOWN_RECEIPT and value.get("unknown") is True
        if (
            part.tool_name == "present"
            and value.get("kind") == "orchmesh.files.v1"
            and publication != "succeeded"
        ):
            failed = publication is not None
            value = (
                {"error": "任务未成功，文件没有发布。"}
                if failed
                else {"kind": "orchmesh.pending.v1"}
            )
        if part.tool_name == "ask_user_question":
            value = {"answers": [{"id": k, "selected": v} for k, v in value.items()]}
    rendered = (
        value
        if isinstance(value, str)
        else json.dumps(value, default=str, ensure_ascii=False)
    )
    return {
        "role": "toolResult",
        "toolCallId": part.tool_call_id,
        "isError": failed,
        **({"isUnknown": True} if unknown else {}),
        "content": [{"type": "text", "text": rendered}],
        "timestamp": milliseconds(part.timestamp),
    }


def timing(response: ModelResponse) -> dict:
    start = response.request_timestamp
    end = (
        (start + response.duration)
        if start and response.duration is not None
        else response.timestamp
    )
    seen = (response.metadata or {}).get("orchmesh_visible")
    return {
        "timestamp": milliseconds(end),
        "requestAt": milliseconds(start) if start else None,
        "finishReason": response.finish_reason,
        "firstTokenTime": seen
        if type(seen) is int
        and start
        and milliseconds(start) <= seen <= milliseconds(end)
        else None,
    }


def _can_show_arguments(part: ToolReturnPart | RetryPromptPart) -> bool:
    if not isinstance(part, ToolReturnPart) or part.outcome != "success":
        return False
    if part.tool_name == "remember_preference":
        return False
    if part.tool_name == "ask_user_question" or not isinstance(part.content, dict):
        # The keys of a validated answer are user-facing question headers.
        return True
    # A successful framework call can still report a rejected or unknown
    # operation. A nonzero command exit confirms execution.
    return not (part.content.get("error") or part.content.get("unknown"))


def public_steps(messages, *, publication: str | None = None) -> list[dict]:
    """Resolve each call once, in its own Task and in provider order."""
    out = []
    # Harness supplies a run ID for each call of Agent.run. Keep it private.
    # A deferred tool's return still belongs to the step that requested it.
    # A partial stream or a rejected call can contain arbitrary unvalidated
    # input. Pair by call ID; deferred questions and waits are already
    # validated when the saved batch becomes visible.
    pending: dict[str, tuple[ToolCallPart, ChatTool]] = {}
    previous_run = None
    turn = 1
    for m in messages:
        if isinstance(m, ModelResponse):
            if m.run_id:
                if previous_run and m.run_id != previous_run:
                    turn += 1
                previous_run = m.run_id
            blocks = []
            for part in m.parts:
                if block := assistant_part(part):
                    blocks.append(block)
                    if isinstance(part, ToolCallPart) and isinstance(block, ChatTool):
                        pending[part.tool_call_id] = part, block
            if blocks:
                out.append(
                    {
                        "role": "assistant",
                        "content": blocks,
                        "turn": turn,
                        **timing(m),
                        "usage": {
                            "inputTokens": m.usage.input_tokens,
                            "outputTokens": m.usage.output_tokens,
                        },
                    }
                )
        if isinstance(m, ModelRequest):
            for part in m.parts:
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    out.append(
                        {
                            "role": "user",
                            "content": [{"type": "text", "text": part.content}],
                            "timestamp": milliseconds(part.timestamp),
                        }
                    )
                elif (
                    isinstance(part, (ToolReturnPart, RetryPromptPart))
                    and part.tool_call_id
                ):
                    reply = result(part, publication)
                    pair = pending.pop(part.tool_call_id, None)
                    if pair:
                        call, block = pair
                        block.result = reply["content"][0]["text"]
                        block.isError = reply["isError"]
                        if call.tool_name == part.tool_name and _can_show_arguments(
                            part
                        ):
                            block.args = arguments(call)
                    # Keep the receipt's own time and ordering for the timeline.
                    out.append(reply)
    # Do not change the saved history prefix when an answer arrives.
    for call, block in pending.values():
        if call.tool_name in {"ask_user_question", "wait_for_tasks", "get_task_result"}:
            block.args = arguments(call)
    return out


def timeline_rows(steps: list[dict]) -> list[dict]:
    """The observation API exposes separate calls and receipts in step order."""
    rows = []
    for row in steps:
        if row["role"] == "assistant":
            blocks = [
                {
                    "type": "toolCall",
                    "id": p.toolCallId,
                    "name": p.toolName,
                    "arguments": p.args,
                }
                if isinstance(p, ChatTool)
                else p
                for p in row["content"]
            ]
            row = {**row, "content": blocks}
        rows.append(row)
    return rows


def project(messages, *, publication: str | None = None) -> list[dict]:
    return timeline_rows(public_steps(messages, publication=publication))


async def entries(session, task: Task):
    if (
        task.legacy
        or not task.started_at
        or session.get_bind().dialect.name != "postgresql"
    ):
        return []
    log = await store(session)
    prefix = task.inputs.start_after_entry
    # Fork histories share linked entries. Ask the official scoped store for
    # the tail first so N tasks in a chat don't decode all N prefixes again.
    limit = 16 if prefix else None
    while True:
        rows = await log.load_entries(
            task.session_id, scope=str(task.owner_id), limit=limit
        )
        if not rows or not prefix or not limit:
            return rows or []
        if rows[0].parent_id == prefix:
            return rows
        offset = next((i for i, entry in enumerate(rows) if entry.id == prefix), None)
        if offset is not None:
            return rows[offset + 1 :]
        if len(rows) < limit or rows[0].parent_id is None:
            raise ValueError("History has no validated path to the parent entry")
        limit *= 2


def _distinct_mcp_ids(messages: list[dict]) -> None:
    """Disambiguate reused provider IDs on the display copy, including live calls."""
    seen: set[str] = set()
    pending: dict[str, str] = {}
    for index, message in enumerate(messages):
        if message["role"] == "toolResult":
            raw = message["toolCallId"]
            messages[index] = {**message, "toolCallId": pending.pop(raw, raw)}
        elif message["role"] == "assistant":
            pending.clear()
            for position, block in enumerate(message["content"]):
                if block["type"] != "toolCall":
                    continue
                raw = block["id"]
                if block["name"].startswith("mcp__"):
                    message["content"][position] = block = block.copy()
                    while block["id"] in seen:
                        block["id"] += f":{index}"
                    pending[raw] = block["id"]
                seen.add(block["id"])


async def task_steps(session, task: Task, live=None) -> list[dict]:
    if task.legacy:
        return (
            await session.scalar(
                text("""
            SELECT messages FROM task_v1_archive
            WHERE owner_id=:owner AND id=:tid AND conversation_id=:cid
        """),
                {"owner": task.owner_id, "tid": task.id, "cid": task.conversation_id},
            )
            or []
        )
    if live and task.status == "running" and live.get(task.id):
        messages = list(live[task.id])
    else:
        messages = public_steps(
            [e.message for e in await entries(session, task)], publication=task.outcome
        )
    return messages


async def display(session, task: Task, live=None) -> list[dict]:
    if task.workflow_version_id:
        return []
    steps = await task_steps(session, task, live)
    if task.legacy:
        return steps
    messages = timeline_rows(steps)
    if task.is_report:
        return [row for row in messages if row["role"] != "user"]
    if not messages:
        messages = [user_message(task)]
    if messages[0]["role"] == "user":
        # Preserve the original request even when the model also received a quote.
        messages[0] = user_message(task)
    _distinct_mcp_ids(messages)
    return messages


async def stream(ctx, events):
    """Optional live text, replaceable after disconnect or replay."""
    app = ctx.deps.app
    tid = ctx.deps.turn.token.task_id
    stamp = None
    parts = {}
    base = public_steps(ctx.messages[ctx.deps.turn.offset :])
    async for event in events:
        if tid not in app.live:
            continue
        if isinstance(event, PartStartEvent):
            parts[event.index] = event.part
        elif isinstance(event, PartDeltaEvent) and event.index in parts:
            parts[event.index] = event.delta.apply(parts[event.index])
        else:
            continue
        blocks = [block for p in parts.values() if (block := assistant_part(p))]
        if blocks:
            if stamp is None and any(
                isinstance(b, ChatTool) or b.get("text") for b in blocks
            ):
                stamp = milliseconds(now_utc())
            app.live[tid] = [
                *base,
                {
                    "role": "assistant",
                    "content": blocks,
                    "timestamp": stamp or milliseconds(now_utc()),
                },
            ]


async def effective_prompt(session, task):
    if (
        task.workflow_version_id
        or task.legacy
        or session.get_bind().dialect.name != "postgresql"
    ):
        return None
    root = await (await store(session)).load(task.session_id, scope=str(task.owner_id))
    if not root:
        return None
    # Opening a continuation forks an inherited prefix before the first request.
    # Never attribute that prior task's last request to the new task.
    own = await entries(session, task)
    if not any(isinstance(e.message, ModelRequest) for e in own):
        return None
    inherited = len(root.messages) - len(own)
    for i in reversed(range(len(root.messages))):
        m = root.messages[i]
        if isinstance(m, ModelRequest):
            start = (m.metadata or {}).get("orchmesh_history_from", 0)
            details = (m.metadata or {}).get("orchmesh_context", {})
            visible = project(
                completed(list(root.messages[start:inherited])), publication="succeeded"
            )
            visible.extend(
                project(
                    project_outputs(
                        list(root.messages[inherited : i + 1]),
                        tight=bool(details.get("tight")),
                        # Older requests only retained the latest two results.
                        retain_short_evidence=details.get("retain_short_evidence")
                        is True,
                    ),
                    publication=task.outcome,
                )
            )
            return {
                "captured_at": utc(m.timestamp or task.created_at).isoformat(),
                "task_id": task.id,
                "session_id": task.session_id,
                "model": task.model["id"],
                "boundary": "pydantic-ai-request",
                "input": {
                    "system": m.instructions,
                    "messages": visible,
                    "tools": (m.metadata or {}).get("orchmesh_tools", []),
                    "omitted_messages": start,
                    "context": {
                        key: details[key]
                        for key in (
                            "policy",
                            "estimated_message_tokens_before_context",
                            "tight",
                            "reference_data",
                            "check_preferences_at_send",
                            "check_history_at_send",
                        )
                        if key in details
                    },
                },
            }
    return None


def events(task: Task, messages: list[dict]) -> list[dict]:
    """A stable public sequence for the saved prefix. No live deltas in the cursor."""
    out = []

    def add(kind, ts, **data):
        out.append({"seq": len(out), "type": kind, "time": ts, "data": data})

    start = milliseconds(task.created_at)
    turn = 1
    add("turn/start", start, turn=turn)
    step = 0
    for message in messages:
        ts = message.get("timestamp") or start
        role = message.get("role")
        blocks = message.get("content", [])
        if role == "user":
            add("user/message", ts, turn=turn, content=blocks, source={"kind": "user"})
        if role == "assistant":
            request = message.get("requestAt") or ts
            if step:
                add("step/end", request, turn=turn, step=step)
                if message.get("turn", turn) != turn and not getattr(
                    task, "legacy", False
                ):
                    add("turn/end", request, turn=turn, reason={"kind": "deferred"})
                    turn += 1
                    step = 0
                    add("turn/start", request, turn=turn)
            step += 1
            add("step/start", request, turn=turn, step=step)
            add(
                "assistant/message",
                ts,
                turn=turn,
                step=step,
                message=message,
                usage=message.get("usage", {}),
                timing={
                    "firstTokenTime": message.get("firstTokenTime"),
                    "finishReason": message.get("finishReason"),
                },
            )
            for part in blocks if isinstance(blocks, list) else []:
                if part.get("type") == "toolCall":
                    add(
                        "tool/call",
                        ts,
                        turn=turn,
                        step=step,
                        callId=part["id"],
                        name=part["name"],
                        arguments=part["arguments"],
                    )
        if role == "toolResult":
            add(
                "tool/result",
                ts,
                turn=turn,
                step=step,
                message={
                    **message,
                    "source": {"kind": "tool", "callId": message["toolCallId"]},
                },
            )
    if task.finished_at:
        end = milliseconds(task.finished_at)
        if step:
            add("step/end", end, turn=turn, step=step)
        reason = {
            "succeeded": "completed",
            "failed": "error",
            "cancelled": "aborted",
            "expired": "interrupted",
        }
        add("turn/end", end, turn=turn, reason={"kind": reason[task.status]})
    return out
