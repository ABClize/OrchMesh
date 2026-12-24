"""Select bounded, verbatim context without making a second model request."""

import re
from dataclasses import dataclass

from .evidence import Branch
from .recall import excerpt
from .result_pages import line_start, literal

# Split a Han run into overlapping phrases. The upstream BM25 tokenizer keeps
# the entire run as one word. Never split a business identifier into its digits.
_WORD = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-_.:/][a-z0-9]+)*", re.I)
_ID_WEIGHT = 20
_BACK = re.compile(
    r"之前|上次|上回|上一?[个轮份条步]|先前|前面|当时|原来|刚才|刚刚|刚[查给做]|那[份次个条批]|"
    r"这[份次个条批]|最初|最早|原始|早先|约定|提过|还记得|沿用|前文|历史|回顾|"
    r"\b(previous|before|original|earlier|prior|last|again|above|recall)\b",
    re.I,
)
_COMMON = frozenset(
    (
        "什么 哪个 哪些 怎么 如何 一下 不要 不用 回复 只回 只要 不知 知道 有没有 上次 "
        "之前 刚才 那个 这个 一个 不能 可以 请问 需要 还是 现在 确认 完整 要求 内容"
    ).split()
)
_STOP = frozenset(
    (
        "the this that with have what where which from for and was are were "
        "not please give only previous earlier before"
    ).split()
)


_ROW = re.compile(
    r"第\s*([1-9]\d{0,5})\s*[行条项]|\b(?:row|line|item)\s*#?([1-9]\d{0,5})\b", re.I
)


def _requested_line(prompt: str) -> int | None:
    rows = list(_ROW.finditer(prompt))
    if len(rows) != 1:
        return None
    return int(rows[0].group(1) or rows[0].group(2))


def terms(query: str) -> dict[str, int]:
    """Favor a full key, then phrases, then short words."""
    weights = {}
    for token in _WORD.findall(query.lower()):
        if token[0].isascii():
            if len(token) >= 3 and token not in _STOP:
                weights[token] = _ID_WEIGHT if any(c.isdigit() for c in token) else 4
            continue
        for size in (2, 3):
            for i in range(len(token) - size + 1):
                term = token[i : i + size]
                if term not in _COMMON:
                    weights[term] = size - 1
    return weights


@dataclass(frozen=True)
class Hit:
    score: int
    ago: int
    role: str
    text: str
    offset: int
    ref: str | None = None

    def material(self) -> dict:
        data = {"距当前轮次": self.ago, "来源": self.role, "原文": self.text}
        if self.ref:
            data.update(ref=self.ref, offset=self.offset)
        return data


def select(data: Branch, prompt: str, visible: set[str]) -> list[dict]:
    """Match against the actual user request. Ignore quoted/attached material."""
    # A leading UI label is not a search term. Do not use pasted documents as
    # giant queries or scan receipts on unrelated data ingestion turns.
    query = re.sub(r"^\s*\[[^\]\n]{1,64}\]\s*", "", prompt)
    if len(query) > 1024:
        # A long pasted paragraph has no separate request to match against.
        # Taking its first N characters as a query rewards boilerplate.
        query = query.partition("\n")[0]
        if len(query) > 320:
            return []
    back = bool(_BACK.search(query))
    number = _requested_line(query)
    words = terms(query)
    if not words and not (number or back):
        return []
    keys = sorted(words, key=lambda word: -words[word])[:32]
    ids = {word: literal(word) for word in keys if words[word] == _ID_WEIGHT}
    lookup = bool(ids and query.rstrip().endswith(("?", "？")))

    def locate(text: str) -> tuple[int, int, bool]:
        lower = text.lower()
        score = 0
        focus = None
        matched_id = False
        unique = None
        for term in keys:
            if term in ids:
                match = ids[term].search(text)
                if not match:
                    continue
                index = match.start()
                matched_id = True
                # A report may repeat its order ID on every line. Focus the
                # excerpt on the specific item when both IDs are requested.
                if (
                    len(ids) > 1
                    and unique is None
                    and not ids[term].search(text, match.end())
                ):
                    unique = index
            else:
                index = lower.find(term)
            if index >= 0:
                if focus is None:
                    focus = index
                score += words[term]
        return score, unique if unique is not None else focus or 0, matched_id

    hits = []
    for ago, turn in enumerate(reversed(data.exchanges), 1):
        topic = locate(turn.prompt)
        for role, text, located in (
            ("用户原话", turn.prompt, topic),
            ("助手答复", turn.answer, None),
        ):
            if not text or text in visible:
                continue
            score, focus, _ = located or locate(text)
            if score >= (1 if back else 4):
                start, clip = excerpt(text, focus, 440)
                hits.append(Hit(score, ago, role, clip, start))
        if not (back or number or lookup):
            continue
        for record in reversed(turn.records):
            score, focus, matched_id = locate(record.text)
            if number:
                position = line_start(record.text, number)
                if position is None:
                    continue
                focus = position
                score += 24
            score += min(topic[0], 10)
            if not score or (not back and not number and not matched_id):
                continue
            start, clip = excerpt(record.text, focus, 620)
            hits.append(Hit(score + 2, ago, record.source, clip, start, record.ref))

    chosen = []
    seen = set()
    for hit in sorted(hits, key=lambda h: (-h.score, h.ago)):
        if hit.text in seen:
            continue
        seen.add(hit.text)
        chosen.append(hit.material())
        if len(chosen) == 3:
            break
    return chosen
