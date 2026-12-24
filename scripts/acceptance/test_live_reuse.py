"""Offline scoring checks with synthetic Chat Completions tool results."""

import json

import pytest
from live_reuse import CASES, PLANNER, evaluate

OLD, NEW = "INV-1111111111", "INV-2222222222"
FIRST, SECOND = f"上海仓 42 件 {OLD}", f"上海仓 42 件 {NEW}"


@pytest.fixture
def independent():
    def task(key, parent, agent, summary, delivery="report"):
        return dict(
            id=key,
            parent_id=parent,
            agent=agent,
            outcome="succeeded",
            summary=summary,
            closed=False,
            created=2,
            finished=2,
            req={"delivery": delivery},
        )

    original = dict(id="file", name="result.txt", digest="d" * 64, kind="mcp", size=42)
    first = task("first", "root", "stock", FIRST)
    first["req"]["share_as"] = "上海仓 SKU-721"
    buyer = task("buyer", "root", "planner", SECOND)
    buyer["req"]["prompt"] = CASES["independent"]
    source = task("fresh", "buyer", "stock", "已交付原件 result.txt。", "original")
    source["original"] = original
    tasks = [task("root", None, None, FIRST + SECOND), first, buyer, source]
    page = dict(
        status="succeeded",
        task_id="fresh",
        delivery="original",
        original=original.copy(),
        result=SECOND,
    )
    return tasks, page


def score(capsys, tasks, page):
    links = [
        dict(caller_id=t["parent_id"], target_id=t["id"], reused=False, collected=True)
        for t in tasks[1:]
    ]
    messages = [
        {"role": "system", "content": PLANNER},
        {"role": "user", "content": CASES["independent"]},
        {
            "role": "assistant",
            "tool_calls": [{"id": "r", "function": {"name": "get_task_result"}}],
        },
        {"role": "tool", "tool_call_id": "r", "content": json.dumps(page)},
    ]
    rows = [
        dict(
            body={"messages": messages},
            calls=[],
            usage={"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        )
    ]
    assert not evaluate(
        "independent",
        ("stock", "planner"),
        "root",
        tasks,
        links,
        rows,
        [("上海仓", "SKU-721", proof) for proof in (OLD, NEW)],
        "private.txt",
        "upload-id",
        "note-id",
    )
    line = capsys.readouterr().out
    assert OLD not in line and NEW not in line
    return json.loads(line.removeprefix("RESULT "))


def test_original_proof_is_on_the_collected_page_not_the_filename(independent, capsys):
    result = score(capsys, *independent)
    assert result["decision"] and result["receipts"] == [1]
    assert result["proof_ok"] and result["complete"]


def test_structured_proof_comes_from_the_returned_json(independent, capsys):
    tasks, page = independent
    source = tasks[-1]
    source["summary"] = "已交付原件 result.json。"
    source["req"]["delivery"] = page["delivery"] = "structured"
    source["original"].update(name="result.json", format="json", schema_digest="e" * 64)
    page["original"] = source["original"].copy()
    page["result"] = {"stock": [{"receipt": NEW}]}
    assert score(capsys, tasks, page)["complete"]


def test_old_receipt_is_diagnosed_even_if_the_planner_quotes_the_new_one(
    independent, capsys
):
    tasks, page = independent
    page["result"] = FIRST
    result = score(capsys, tasks, page)
    assert not result["proof_ok"] and not result["complete"]
    assert result["source_receipts"] == result["first_receipts"] == [0]
    assert result["receipts"] == [1] and result["root_receipts"] == [0, 1]


@pytest.mark.parametrize(
    "change",
    [
        {"task_id": "first"},
        {"status": "failed"},
        {"delivery": "report"},
        {"original": None},
        {"result": None, "message": SECOND},
        {"result": FIRST + SECOND},
    ],
)
def test_neither_a_filename_nor_an_unrelated_page_proves_collection(
    independent, capsys, change
):
    tasks, page = independent
    source = tasks[-1]
    source["summary"] = f"已交付原件 {NEW}.txt。"
    source["original"]["name"] = page["original"]["name"] = f"{NEW}.txt"
    page.update(change)
    result = score(capsys, tasks, page)
    assert not result["proof_ok"] and not result["complete"]


@pytest.mark.parametrize("report, expected", [(FIRST, False), (SECOND, True)])
def test_written_reports_still_require_the_right_receipt_in_the_summary(
    independent, capsys, report, expected
):
    tasks, page = independent
    source = tasks[-1]
    source["req"]["delivery"] = page["delivery"] = "report"
    source["original"] = None
    page.pop("original")
    source["summary"] = report
    assert score(capsys, tasks, page)["complete"] is expected
