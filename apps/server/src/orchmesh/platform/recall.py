"""Search the authorized part of one inherited Harness conversation."""

import asyncio
import re
from dataclasses import dataclass, replace
from typing import Annotated

from pydantic import Field
from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart
from pydantic_ai_harness.conversation_search import (
    ConversationSearchToolset,
    HistoryMatch,
)
from pydantic_ai_harness.step_persistence import RunRecord

from . import evidence
from .coordination import authorized
from .dependencies import RunDeps
from .result_pages import literal
from .tool_errors import PlatformToolError

MAX_ENTRIES = evidence.MAX_ENTRIES


async def branch(ctx: RunContext[RunDeps]) -> evidence.Branch:
    async with ctx.deps.app.db.sessions.begin() as session:
        task = await authorized(session, ctx.deps.turn.token)
        return await evidence.load(
            session,
            task,
            limit=MAX_ENTRIES,
            frozen=ctx.deps.turn.heads,
            directory=ctx.deps.app.settings.data_dir.resolve(),
        )


def _message(index: int, text: str) -> ModelMessage:
    return (
        ModelResponse([TextPart(text)])
        if index % 2
        else ModelRequest.user_text_prompt(text)
    )


@dataclass
class _Exchanges:
    """Use Harness BM25 on visible question/answer text, never raw log parts."""

    texts: list[str]

    async def list_runs(self) -> list[RunRecord]:
        return [RunRecord(run_id="history", conversation_id="current")]

    async def run_history(self, *, run_id: str) -> list[ModelMessage]:
        if run_id != "history":
            return []
        return [_message(i, text) for i, text in enumerate(self.texts)]


def excerpt(text: str, position: int, size: int = 380) -> tuple[int, str]:
    """Keep the located text in view, including matches far into a receipt."""
    start = max(0, min(position - size // 3, len(text) - size))
    end = start + size
    return start, ("…" if start else "") + text[start:end] + (
        "…" if end < len(text) else ""
    )


@dataclass
class _Literal:
    """Harness SearchableHistorySource for identifiers and unsegmented text."""

    matches: list[HistoryMatch]

    async def search(
        self,
        query: str,
        *,
        conversation_id: str | None,
        run_id: str | None,
        limit: int,
        context_lines: int,
    ) -> list[HistoryMatch]:
        if conversation_id != "current" or run_id is not None:
            return []
        return self.matches[:limit]


def _source(data: evidence.Branch, query: str) -> _Literal | _Exchanges:
    pattern = literal(query)
    hits = []
    related = []
    for i in reversed(range(len(data.exchanges))):
        turn = data.exchanges[i]
        topic = pattern.search(turn.prompt)
        for record in reversed(turn.records):
            match = pattern.search(record.text)
            if match or (len(related) < 3 and (pattern.search(record.source) or topic)):
                start, text = excerpt(record.text, match.start() if match else 0, 300)
                result = f"{record.source} ref={record.ref} offset={start} | {text}"
                (hits if match else related).append(
                    HistoryMatch(
                        messages=[_message(1, result)], conversation_id="current"
                    )
                )
                if len(hits) == 3:
                    break
        for j, text in enumerate((turn.prompt, turn.answer)):
            if match := pattern.search(text):
                index = i * 2 + j
                hits.append(
                    HistoryMatch(
                        messages=[_message(index, excerpt(text, match.start())[1])],
                        conversation_id="current",
                        first_index=index,
                    )
                )
        if len(hits) >= 3:
            break
    if hits or related or re.search(r"[\d\u3400-\u9fff]", query):
        return _Literal((hits + related)[:3])
    return _Exchanges(
        [s for turn in data.exchanges for s in (turn.prompt, turn.answer)]
    )


async def search_history(
    ctx: RunContext[RunDeps],
    query: Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")],
) -> str:
    """Search this branch's earlier user messages, answers, receipts and reports.

    Use short phrases or exact identifiers. Read more with read_tool_result(ref).
    This only reads saved data. Do not repeat an old action to reconstruct its result.
    """
    data = await branch(ctx)
    if not data.exchanges:
        raise PlatformToolError("HISTORY_UNAVAILABLE", "没有可查询的历史问答。")
    query = query.strip()
    search = ConversationSearchToolset[RunDeps](
        await asyncio.to_thread(_source, data, query),
        tool_id="history",
        scope="conversation",
        max_matches=3,
        context_lines=0,
    )
    result = await search.search_conversation_history(
        replace(ctx, conversation_id="current"), query
    )
    if data.partial:
        return (
            f"这次最多查了最近 {MAX_ENTRIES} 条记录，未搜索更早记录。"
            f"原件太多或内容太长时，部分原件也可能没查到。\n{result}"
        )
    return result
