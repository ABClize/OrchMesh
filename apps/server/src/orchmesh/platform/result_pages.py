"""Resolve requests against the original, without repeated summary pages."""

import json
import re
from decimal import Decimal, InvalidOperation

from pydantic import AliasPath
from pydantic_ai import ModelRetry
from pydantic_core import PydanticUndefined

_ROW = re.compile(
    r"第\s*([1-9]\d{0,5})\s*[行条项]|\b(?:row|line|item)\s*#?([1-9]\d{0,5})\b", re.I
)


def requested_line(prompt: str) -> int | None:
    rows = list(_ROW.finditer(prompt))
    if len(rows) != 1:
        return None
    return int(rows[0].group(1) or rows[0].group(2))


def literal(query: str) -> re.Pattern[str]:
    """Keep a short numeric ID from matching a different, longer ID."""
    term = re.escape(query)
    if query.isdigit():
        term = rf"(?<!\d){term}(?!\d)"
    elif re.fullmatch(r"[a-z0-9]+(?:[-_.:/][a-z0-9]+)*", query, re.I) and any(
        c.isdigit() for c in query
    ):
        term = rf"(?<![a-z0-9_-]){term}(?![a-z0-9_-])"
    return re.compile(term, re.IGNORECASE)


_LABEL = re.compile(
    r"(?im)^[ \t]*(?:(?:line|row|item)[ \t]*#?[ \t]*([0-9]{1,6})(?![a-z0-9_])"
    r"|第[ \t]*([0-9]{1,6})[ \t]*[行条项])"
)


def line_start(text: str, number: int) -> int | None:
    # A missing or ambiguous row in a numbered ledger is not a physical line.
    labeled = False
    position = None
    for match in _LABEL.finditer(text):
        labeled = True
        if int(match[1] or match[2]) == number:
            if position is not None:
                return None
            position = match.start()
    if labeled:
        return position
    start = 0
    for _ in range(number - 1):
        start = text.find("\n", start) + 1
        if not start:
            return None
    return start if start < len(text) else None


RESULT_PAGE_CHARS = 1400


def _unambiguous(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate keys")
    return result


def _checked_float(token: str) -> float:
    # A field lookup re-serializes the value. Never certify a token that
    # would become a different number (e.g. 1e-999 -> 0.0) in that round trip.
    value = float(token)
    if Decimal(str(value)) != Decimal(token):
        raise ValueError("Lossy JSON number")
    return value


def _check_depth(value: dict | list, depth: int = 1) -> None:
    # PA serializes tool returns inside a Conversation. Keep room for its
    # envelopes below pydantic-core's JSON recursion limit on replay.
    if depth > 64:
        raise ValueError("JSON nesting too deep for a typed tool return")
    for child in value.values() if isinstance(value, dict) else value:
        if isinstance(child, (list, dict)):
            _check_depth(child, depth + 1)


def structured_document(raw: object) -> dict | list:
    """One strict interpretation at selection, publication and field lookup."""
    try:
        value = (
            json.loads(
                raw.removeprefix("\ufeff"),
                object_pairs_hook=_unambiguous,
                parse_float=_checked_float,
            )
            if isinstance(raw, str)
            else raw
        )
        if not isinstance(value, (dict, list)):
            raise ValueError("Expected an object or array")
        _check_depth(value)
        # Reject overflow, non-finite values and unpaired surrogates.
        json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        return value
    except (ValueError, RecursionError, TypeError, InvalidOperation):
        raise ValueError("Invalid structured data") from None


def result_page(
    summary: str | None,
    offset: int | None,
    limit: int | None,
    *,
    line: int | None = None,
    query: str | None = None,
    json_path: list[str | int] | None = None,
    prompt: str = "",
    source: dict | None = None,
) -> dict:
    """Keep the archived answer intact. Offsets count original Unicode characters."""
    if sum(x is not None for x in (line, query, json_path, offset)) > 1:
        raise ModelRetry("请选择一种定位方式。")
    if summary is None:
        return {"result": None}
    total = len(summary)
    typed = source and source.get("format") == "json"
    whole = typed and offset is None and line is None and query is None
    if json_path is not None or whole:
        if not source or not (typed or source["name"].lower().endswith(".json")):
            raise ModelRetry("只有已交付的 JSON 原件可以按字段读取。")
        try:
            document = structured_document(summary)
        except ValueError:
            raise ModelRetry("原件不是可读取的 JSON 对象或数组。") from None
        if json_path is None:
            if total <= (limit or RESULT_PAGE_CHARS):
                return {"found": True, "result": document}
            return {
                "preview": True,
                "result_chars": total,
                "result": None,
                "structure": {"items": len(document)}
                if isinstance(document, list)
                else {"keys": [k[:100] for k in list(document)[:10]]},
                "read": "用 json_path 取字段，或用 offset 从 0 开始取原文。",
            }
        value = AliasPath("result", *json_path).search_dict_for_path(
            {"result": document}
        )
        if value is PydanticUndefined:
            return {"found": False, "result": None}
        if len(json.dumps(value, ensure_ascii=False)) > (limit or 4096):
            raise ModelRetry("字段过大，请选择更具体的字段。")
        return {"found": True, "result": value, "json_path": json_path}
    if offset is None:
        inferred = requested_line(prompt) if not query else None
        number = line or inferred
        if number or query:
            if number:
                start = line_start(summary, number)
            else:
                match = literal(query or "").search(summary)
                start = match.start() if match else None
            if start is not None and start >= 0:
                end = summary.find("\n", start)
                end = total if end < 0 else end
                if query:
                    start = max(
                        summary.rfind("\n", 0, start) + 1,
                        start - (limit or RESULT_PAGE_CHARS) // 4,
                    )
                stop = min(end, start + (limit or RESULT_PAGE_CHARS))
                return {
                    "found": True,
                    "result": summary[start:stop],
                    "offset": start,
                    "result_chars": total,
                    "next_offset": stop if stop < end else None,
                    **({"line": number} if number else {}),
                }
            if line or query or _LABEL.search(summary):
                return {"found": False, "result": None, "result_chars": total}
    if offset is None and limit is None:
        if total <= RESULT_PAGE_CHARS:
            return {"result": summary}
        gap = "\n…\n"
        head = RESULT_PAGE_CHARS // 2
        tail = total - (RESULT_PAGE_CHARS - head - len(gap))
        return {
            "result": summary[:head] + gap + summary[tail:],
            "preview": True,
            "result_chars": total,
            "next_offset": head,
            "tail_offset": tail,
        }
    start = offset or 0
    end = start + (limit or RESULT_PAGE_CHARS)
    return {
        "result": summary[start:end],
        "result_chars": total,
        "offset": start,
        "next_offset": end if end < total else None,
    }
