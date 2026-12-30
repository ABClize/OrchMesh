"""Bound the model view and page authorized results without re-running tools."""

import hashlib
import json
from dataclasses import dataclass, replace
from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.tools import ToolDefinition

from .delivery import receipt_key
from .dependencies import RunDeps
from .tool_errors import PlatformToolError

# Only plain, confirmed data. PA re-parses its typed capability/search returns.
_CONTROL = {
    "present",
    "get_task_result",
    "remember_preference",
    "ask_user_question",
    "wait_for_tasks",
    "read_tool_result",
    "search_history",
}
_SMALL = 480


def _payload(part) -> str | None:
    if (
        type(part) is not ToolReturnPart
        or part.tool_name in _CONTROL
        or part.outcome != "success"
    ):
        return None
    text = part.model_response_str()
    return text if len(text) > _SMALL or receipt_key(part) else None


def _ref(part: ToolReturnPart, text: str) -> str:
    # IDs can repeat after a human pause. The same key must still work after
    # Pydantic AI joins adjacent result messages on resume.
    if key := receipt_key(part):
        return key[:24]
    digest = hashlib.sha256()
    for item in (part.tool_name, part.tool_call_id, text):
        digest.update(item.encode())
        digest.update(b"\0")
    return digest.hexdigest()[:24]


def _available(ctx: RunContext[RunDeps]):
    for message in reversed(ctx.messages[ctx.deps.turn.offset :]):
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if type(part) is ToolReturnPart and (text := _payload(part)):
                    yield part, text


async def offer_result_reader(ctx: RunContext[RunDeps], tool: ToolDefinition):
    return tool if ctx.deps.turn.past_results or next(_available(ctx), None) else None


async def read_tool_result(
    ctx: RunContext[RunDeps],
    ref: Annotated[str, Field(pattern="^[a-f0-9]{24}$")],
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=1600)] = 1000,
    query: Annotated[str, Field(min_length=1, max_length=120)] | None = None,
) -> dict:
    """Read a result by ref from a preview, historical excerpt or search_history.

    Reads existing evidence only. Character offsets start at zero. Optionally
    locate an exact substring from offset, then return surrounding text.
    """
    for part, text in _available(ctx):
        if _ref(part, text) == ref:
            if part.tool_name.startswith("mcp__"):
                from .coordination import authorized, require_resources

                async with ctx.deps.app.db.sessions.begin() as session:
                    task = await authorized(session, ctx.deps.turn.token)
                    await require_resources(session, task)
            return _page(ref, text, offset, limit, query)
    if ctx.deps.turn.past_results:
        from .recall import branch

        history = await branch(ctx)
        for exchange in history.exchanges:
            for record in exchange.records:
                if record.ref == ref:
                    page = _page(ref, record.text, offset, limit, query)
                    return {**page, "history": True, "source": record.source}
    raise PlatformToolError("RESULT_NOT_FOUND", "原文不存在或无权读取，请核对引用。")


def _page(ref: str, text: str, offset: int, limit: int, query: str | None) -> dict:
    start = offset
    if query:
        match = text.find(query, offset)
        if match < 0:
            return {"ref": ref, "found": False, "chars": len(text)}
        start = max(offset, match - limit // 4)
    end = min(start + limit, len(text))
    return {
        "ref": ref,
        "offset": start,
        "chars": len(text),
        "text": text[start:end],
        "next_offset": end if end < len(text) else None,
    }


def delivery(part: ToolReturnPart) -> ToolReturnPart:
    """Do not duplicate file summaries or expose an unpublished page handle."""
    data = part.content
    if not isinstance(data, dict) or data.get("kind") != "orchmesh.files.v1":
        return part
    files = [{key: f[key] for key in ("id", "path") if key in f} for f in data["files"]]
    return replace(part, content={"kind": data["kind"], "files": files})


def _preview(part: ToolReturnPart, text: str, edge: int) -> ToolReturnPart:
    data = {"ref": _ref(part, text), "chars": len(text)}
    if receipt_key(part):
        data["deliver"] = "deliver_result"
    else:
        data["read"] = "read_tool_result"
    if edge:
        # A cut through input schemas loses the middle workflow names. Keep
        # the whole authorized title page or ask for a smaller page instead.
        catalog = part.content
        if (
            part.tool_name == "discover_workflows"
            and isinstance(catalog, dict)
            and isinstance(catalog.get("workflows"), list)
            and all(
                isinstance(item, dict) and isinstance(item.get("name"), str)
                for item in catalog["workflows"]
            )
            and isinstance(catalog.get("total"), int)
        ):
            data["total"] = catalog["total"]
            titles = [item["name"] for item in catalog["workflows"]]
            if len(json.dumps(titles, ensure_ascii=False)) <= 2 * edge:
                data["titles"] = titles
            else:
                data["hint"] = "请减小 discover_workflows 的 limit，按页核对标题。"
        else:
            data["preview"] = text[:edge] + "\n…\n" + text[-edge:]
    if isinstance(part.content, dict):
        for key in (
            "exit_code",
            "status",
            "task_id",
            "next_offset",
            "next_file_offset",
        ):
            if key in part.content and len(str(part.content[key])) <= 100:
                data[key] = part.content[key]
    return replace(part, content=data)


@dataclass
class _Results:
    """Walk from newest to oldest. Never clear PA's typed control records."""

    tight: bool
    remaining_evidence: int
    recent: int = 0
    page_seen: bool = False
    searches: int = 0

    def project(self, part: ToolReturnPart) -> ToolReturnPart:
        if type(part) is not ToolReturnPart or part.outcome != "success":
            return part
        if part.tool_name == "present":
            return delivery(part)
        if part.tool_name in {"save_agent_draft", "list_agent_drafts"} and (
            isinstance(part.metadata, dict) and "agent_card" in part.metadata
        ):
            # Keep the request inspector aligned with what the provider sees.
            # Only the unprojected Harness log should render interactive cards.
            return replace(part, metadata=None)
        if part.tool_name == "search_history":
            self.searches += 1
            if self.searches > (1 if self.tight else 2):
                return replace(part, content="较早的历史搜索已省略，可再次查找。")
            return part
        if part.tool_name == "get_task_result" and isinstance(part.content, dict):
            # Never offer a second route around the delegation check.
            self.recent += 1
            if self.recent <= (1 if self.tight else 2):
                return part
            keys = ("task_id", "status", "offset", "next_offset", "next_file_offset")
            page = {k: part.content[k] for k in keys if k in part.content}
            return replace(part, content={**page, "read": "get_task_result"})
        if part.tool_name == "read_tool_result" and isinstance(part.content, dict):
            if not self.page_seen:
                self.page_seen = True
                return part
            return replace(
                part, content={k: v for k, v in part.content.items() if k != "text"}
            )

        text = _payload(part)
        if text is None:
            return part
        self.recent += 1
        if self.recent > 2:
            # A cross-check may need the skill, input file and several
            # receipts at once. Retain only whole, short, active-run results.
            evidence = part.tool_name in {"read", "run_command"} or (
                part.tool_name.startswith("mcp__")
            )
            if not evidence or len(text) > min(1536, self.remaining_evidence):
                return _preview(part, text, 0)
            self.remaining_evidence -= len(text)
        if len(text) <= (800 if self.tight else 3000):
            if receipt_key(part):
                return replace(
                    part,
                    content={
                        "ref": _ref(part, text),
                        "deliver": "deliver_result",
                        "value": part.content,
                    },
                )
            return part
        return _preview(part, text, 160 if self.tight else 600)


def _call(call: ToolCallPart) -> ToolCallPart:
    if call.tool_name in {"ask_user_question", "wait_for_tasks"}:
        return call
    if call.tool_name == "remember_preference" or len(call.args_as_json_str()) > 2048:
        return replace(call, args={})
    return call


def project_outputs(
    messages: list[ModelMessage],
    *,
    tight: bool = False,
    retain_short_evidence: bool = True,
) -> list[ModelMessage]:
    """Project only the active run. Leave the stored messages and pairs intact."""
    results = _Results(tight, 4096 if retain_short_evidence and not tight else 0)
    view = list(messages)
    for i in reversed(range(len(messages))):
        message = messages[i]
        if isinstance(message, ModelResponse):
            calls = [
                _call(p) if isinstance(p, ToolCallPart) else p for p in message.parts
            ]
            if calls != message.parts:
                view[i] = replace(message, parts=calls)
        else:
            parts = list(message.parts)
            for j in reversed(range(len(parts))):
                part = parts[j]
                if isinstance(part, ToolReturnPart):
                    parts[j] = results.project(part)
            if parts != message.parts:
                view[i] = replace(message, parts=parts)
    return view if view != messages else messages
