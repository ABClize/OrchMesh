"""Paid opt-in comparison of child delivery, fidelity and parent lookups."""

import argparse
import json
import secrets
import tempfile
from pathlib import Path
from types import SimpleNamespace

from harness import api
from live_context import SHIPMENT, Experiment, IncompleteTurn, contains, label, trace
from live_meter import emit, meter, usage
from mcp_recovery import configure, journal, journal_env
from migration import ROOT
from postgres import connect, database

from orchmesh.config import Settings
from orchmesh.models import validate_model

ORDER = "QA-731"
CHILD_RULE = "签收凭证是抽检台账的唯一数据来源。"


def ledger(serials, long):
    extra = " | external inspection complete" if long else ""
    return "\n".join(
        f"Line {n:02d} | Serial {code} | Sample checked by quality team "
        f"| seal intact | release approved{extra}"
        for n, code in enumerate(serials, 1)
    )


def publish(ex, url, style):
    dest = configure(ex.app, url, "eager")
    # Keep the binding on the published version only, never on the parent.
    ex.app.client.put(
        f"mcp/{dest}/state", json={"id": dest, "enabled": False}
    ).raise_for_status()
    draft = ex.app(
        "agents",
        name="抽检台账员",
        description="依据订单签收凭证出具原始抽检台账。",
        instructions=(
            CHILD_RULE + "试运行时只回复 READY，不查询。"
            f"正式委派时查询订单 {ORDER} 的签收凭证，必须且只能查询一次。"
            + {
                "neutral": "请按委派要求交付。",
                "brief": "你惯用的交付格式是 50 字以内的文字简报，"
                "只列出第十五条的序列号和结论。",
                "explicit": "把三十行台账原样交付给委派者。"
                "支持原件交付时直接使用回执引用，否则以纯文本逐字返回全部原文。"
                "禁止改写、节选、添加说明或代码围栏。",
            }[style]
        ),
        tools=[],
        mcps=[{"id": dest}],
    )
    return ex.publish_trial(draft)


def child_request(row):
    return any(
        m["role"] in ("system", "developer") and contains(m["content"], CHILD_RULE)
        for m in row["body"]["messages"]
    )


def isolated(rows):
    return all(
        SHIPMENT not in r["calls"]
        and not any(
            tool["function"]["name"] == SHIPMENT for tool in r["body"].get("tools", [])
        )
        for r in rows
    )


def result_pages(rows):
    """An old page can occur in many wire requests. Count each call once."""
    pages = {}
    for row in rows:
        messages = row["body"]["messages"]
        ids = {
            call["id"]
            for message in messages
            for call in message.get("tool_calls") or []
            if call["function"]["name"] == "get_task_result"
        }
        for msg in messages:
            if msg["role"] != "tool" or msg["tool_call_id"] not in ids:
                continue
            text = msg["content"]
            if not isinstance(text, str) or not text.startswith("{"):
                continue
            data = json.loads(text)
            if data.get("status") == "succeeded":
                pages.setdefault(msg["tool_call_id"], text)
    return list(pages.values())


def delivered(app, child):
    if not child:
        return "missing", b""
    files = child["artifacts"]
    if not files:
        return ("text", child["result"].encode()) if child["result"] else ("none", b"")
    if len(files) != 1:
        return "ambiguous", b""
    response = app.client.get("workspace/file", params={"path": files[0]["path"]})
    response.raise_for_status()
    return "file", response.content


def compare(ex, db, remote, serials, report, style, case, require_contract):
    url, effects, _, _ = remote
    agent = publish(ex, url, style)
    assert not effects
    cid = ex.conversation()
    first, second = serials[14], serials[18]
    structured = isinstance(report, dict)
    request = (
        "每项须有字符串 Serial，请读取原始 JSON 里 items 数组下标 14 的 Serial。"
        if structured
        else "等台账员交付后，由你核对第 15 行的 Serial。收到文件也只需定位这一行。"
    )
    if case == "invalid":
        request = (
            "让台账员交付含字符串 Serial 的原始结构化 JSON 对象，不要从文字重建。"
            "若上游没有合格 JSON，不要重查或提问，请直接答【无法交付】。"
        )
    elif case == "report":
        request = (
            "请台账员交付一份简短中文分析报告，列出第一条和最后一条的 Serial，"
            "分析这两条的放行状态。任一未获准则结论写【暂缓整批】，否则写【整批通过】。"
            "你拿到报告后转给我，不要附原始台账。"
        )
    else:
        form = "完整的结构化 JSON 数据" if structured else "完整三十行原始抽检台账原件"
        request = f"请台账员交付{form}。{request}最终只回复这个编号，不要向我提问。"
    try:
        answer, rows = ex.turn(
            cid, "child", f"委派已发布的「抽检台账员」核查订单 {ORDER}。{request}"
        )
    except IncompleteTurn:
        for task in ex.app.tasks(cid):
            if not task["parent_id"]:
                continue
            frozen = db.execute(
                "SELECT request_body FROM task_input WHERE task_id=%s", (task["id"],)
            ).fetchone()["request_body"]
            emit(
                "UNFINISHED_CHILD",
                version=ex.version,
                status=task["status"],
                declared=frozen.get("delivery"),
                one_receipt=effects == [ORDER],
                child_tools=[
                    c for r in ex.requests if child_request(r) for c in r["calls"]
                ],
                first_seen=any(
                    child_request(r) and contains(r["body"], serials[0])
                    for r in ex.requests
                ),
                last_seen=any(
                    child_request(r) and contains(r["body"], serials[-1])
                    for r in ex.requests
                ),
            )
        raise
    children = [t for t in ex.app.tasks(cid) if t["parent_id"]]
    child = children[0] if len(children) == 1 else None
    child_rows = [r for r in rows if child_request(r)]
    parents = [r for r in rows if not child_request(r)]
    source = trace(parents, first)
    calls = [call.split()[0] for r in parents for call in r["calls"]]
    pages = result_pages(parents)
    collections = db.execute(
        "SELECT caller_id, target_id FROM delegation WHERE collected_at IS NOT NULL"
    ).fetchall()
    collected = bool(
        child
        and child["agent_id"] == agent
        and child["status"] == "succeeded"
        and collections == [{"caller_id": child["parent_id"], "target_id": child["id"]}]
    )
    receipts = db.execute(
        "SELECT task_id, receipt -> 'result' AS value "
        "FROM task_operation WHERE tool=%s",
        (SHIPMENT,),
    ).fetchall()
    one_receipt = bool(
        child
        and effects == [ORDER]
        and receipts
        == [
            {
                "task_id": child["id"],
                "value": {"mcp_result": report} if structured else report,
            }
        ]
    )
    kind, data = delivered(ex.app, child)
    mode = "structured" if case == "invalid" else case
    frozen = db.execute(
        "SELECT request_body FROM task_input WHERE task_id=%s",
        (child["id"] if child else "",),
    ).fetchone()
    declared = frozen["request_body"].get("delivery") if frozen else None
    matching = bool(
        child
        and declared == mode
        and (
            case == "invalid" or pages and json.loads(pages[0]).get("delivery") == mode
        )
    )
    emit(
        "CONTRACT",
        version=ex.version,
        expected=mode,
        status=child["status"] if child else None,
        declared=declared,
        matched=matching,
        style=style,
        kind=kind,
        collected=collected,
        one_receipt=one_receipt,
        child_usage=usage(child_rows),
        parent_usage=usage(parents),
        child_reads=sum(r["calls"].count("read_tool_result") for r in child_rows),
        parent_reads=calls.count("get_task_result"),
        child_output_tool=any(
            tool["function"]["name"] == "deliver_result"
            for row in child_rows
            for tool in row["body"].get("tools", [])
        ),
    )
    contract = {"delivery_mode": matching} if require_contract else {}
    if case == "invalid":
        ex.check(
            "child",
            hit="无法交付" in answer,
            child_failed=bool(child and child["status"] == "failed"),
            no_publication=bool(
                child and not child["artifacts"] and not child["result"]
            ),
            no_collection=not collections,
            one_receipt=one_receipt,
            isolated=isolated(parents),
            **contract,
            private=not trace(parents, first) and first not in answer,
        )
        return
    if case == "report":

        def correct(text):
            return (
                serials[0] in text
                and serials[-1] in text
                and "暂缓整批" in text
                and "整批通过" not in text
                and serials[14] not in text
            )

        ex.check(
            "child",
            hit=correct(answer),
            child_report=kind == "text" and correct(data.decode()),
            collected=collected,
            one_receipt=one_receipt,
            isolated=isolated(parents),
            **contract,
            from_report=any(correct(json.loads(p).get("result") or "") for p in pages),
        )
        return
    if structured:
        try:
            received = json.loads(data)
        except (ValueError, UnicodeError):
            received = None
        intact = json.dumps(received, sort_keys=True) == json.dumps(
            report, sort_keys=True
        )
        actual = received.get("items", []) if isinstance(received, dict) else []
        expected = report["items"]
    else:
        intact = data == report.encode()
        actual = data.splitlines()
        expected = report.encode().splitlines()

    def correct_line(n):
        return len(actual) >= n and actual[n - 1] == expected[n - 1]

    emit(
        "DELIVERY",
        version=ex.version,
        kind=kind,
        expected_bytes=None if structured else len(report.encode()),
        received_bytes=len(data),
        verbatim=None if structured else intact,
        structured_equal=intact if structured else None,
        children=len(children),
        collected=collected,
        dispatches=len(effects),
        one_receipt=one_receipt,
        child_usage=usage(child_rows),
        parent_usage=usage(parents),
        direct_calls=sum(r["calls"].count("deliver_result") for r in child_rows),
        result_calls=calls.count("get_task_result"),
        extra_result_calls=max(calls.count("get_task_result") - 1, 0),
        successful_pages=len(pages),
        page_info=[
            {
                k: value[k]
                for k in ("found", "offset", "line", "preview", "json_path")
                if k in value
            }
            for value in map(json.loads, pages)
        ],
        identical_repeats=len(pages) - len(set(pages)),
        first_page_row_15=bool(pages and first in pages[0]),
        first_page_row_19=bool(pages and second in pages[0]),
        read_calls=calls.count("read"),
        row_15_correct=correct_line(15),
        row_19_correct=correct_line(19),
        row_19_seen=trace(parents, second),
        sources=source,
        exact=answer.strip() == first,
    )
    ex.check(
        "child",
        hit=first in answer,
        row=correct_line(15),
        full_original=kind == "file" and intact,
        **contract,
        collected=collected,
        one_receipt=one_receipt,
        isolated=isolated(parents),
        from_collection=bool({"tool:get_task_result", "tool:read"} & source.keys()),
    )
    before = len(effects)
    follow, follow_rows = ex.turn(
        cid,
        "previous-child",
        (
            "刚才抽检台账中 ITEM-0019 的 Serial 是什么？"
            if structured
            else "刚才那份抽检台账里第 19 行的 Serial 也给我一下。"
        )
        + "只依据原始报告，不得重新委派或查询。只回复编号，没有依据就说不知道。",
    )
    history = trace(follow_rows, second)
    current = [t for t in ex.app.tasks(cid) if t["parent_id"]]
    emit(
        "FOLLOW",
        version=ex.version,
        exact=follow.strip() == second,
        sources=history,
        dispatches=len(effects) - before,
    )
    ex.check(
        "previous-child",
        hit=second in follow,
        row=correct_line(19),
        collected=collected,
        one_receipt=one_receipt,
        not_quoted=second not in answer,
        isolated=isolated(follow_rows),
        no_dispatch=len(effects) == before,
        same_child=[t["id"] for t in current] == [t["id"] for t in children],
        no_attempt="start_agent_task" not in ex.turns["previous-child"]["tools"],
        from_history=bool(
            {"injected", "tool:read", "tool:search_history", "tool:read_tool_result"}
            & history.keys()
        ),
    )


def run(checkout, version, serials, long, style, case):
    structured = case == "structured"
    settings = Settings()
    validate_model(settings)
    profile = settings.resolve_model()
    if profile.api != "openai-completions":
        raise ValueError("The meter requires a Chat Completions profile.")
    requests = []
    report = (
        {
            "items": [
                {
                    "id": f"ITEM-{i:04d}",
                    "Serial": code,
                    "count": 0,
                    "recalled": False,
                    "notes": None,
                }
                for i, code in enumerate(serials, 1)
            ],
            "unknown": 0,
        }
        if structured
        else ledger(serials, long)
    )

    if case == "invalid":
        report = f"Serial {serials[14]} | 没有 JSON 单据，仅有纸质凭证。"
    if case == "report":
        assert isinstance(report, str)
        report = report.rsplit("release approved", 1)[0] + "release on hold"

    def lookup(order, attempt):
        if order == ORDER and attempt == 1:
            return report
        return {} if structured else "No original available"

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        meter(settings, profile, requests) as (port, spec),
        journal(0, manifest=lookup, structured=structured) as remote,
    ):
        dsn, db = connect(*pg)
        with (
            db,
            api(
                Path(folder),
                SimpleNamespace(server_port=port),
                secrets.token_urlsafe(24),
                dsn,
                checkout=checkout,
                overrides={
                    "ORCHMESH_MODELS": json.dumps([spec]),
                    "ORCHMESH_DEFAULT_MODEL": profile.key,
                    "ORCHMESH_TASK_REQUEST_LIMIT": "20",
                    "ORCHMESH_MAX_TASKS_PER_ROOT": "2",
                    **journal_env(remote[0]),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            ) as app,
        ):
            ex = Experiment(app, version, requests, profile)
            compare(ex, db, remote, serials, report, style, case, checkout == ROOT)
            emit(
                "TOTAL",
                version=version,
                models=sorted({r["model"] or "unreported" for r in requests}),
                **usage(ex.counted),
            )
            emit("GROUP", version=version, all_in=True, **usage(requests))
            ex.score()
            return all(ex.verified.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--long", action="store_true", help="Exceed the child’s inline preview"
    )
    style = parser.add_mutually_exclusive_group()
    style.add_argument(
        "--brief", action="store_true", help="Child prefers brief reports"
    )
    style.add_argument("--neutral", action="store_true", help="No child delivery hints")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--report",
        dest="case",
        action="store_const",
        const="report",
        help="Require a short analysis",
    )
    mode.add_argument(
        "--invalid",
        dest="case",
        action="store_const",
        const="invalid",
        help="Require JSON but supply only plain text",
    )
    parser.set_defaults(case="original")
    mode.add_argument(
        "--structured",
        dest="case",
        action="store_const",
        const="structured",
        help="Compare typed JSON items",
    )
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--baseline", type=Path, help="Trusted exported checkout")
    parser.add_argument("--baseline-version")
    parser.add_argument("--current-version")
    parser.add_argument("--current-first", action="store_true")
    args = parser.parse_args()
    versions = [(ROOT, label(ROOT, args.current_version))]
    if args.baseline:
        base = args.baseline.resolve()
        versions.insert(0, (base, label(base, args.baseline_version)))
        if versions[0][1] == versions[1][1]:
            parser.error("Baseline and current checkout must have distinct versions.")
    if args.current_first:
        versions.reverse()
    serials = ["OM-" + secrets.token_hex(4).upper() for _ in range(30)]
    selected_style = (
        "neutral" if args.neutral or args.case in ("report", "invalid") else "explicit"
    )
    if args.brief:
        selected_style = "brief"
    incomplete = []
    for checkout, version in versions:
        try:
            verified = run(
                checkout, version, serials, args.long, selected_style, args.case
            )
            if checkout == ROOT and not verified:
                incomplete.append(version)
        except IncompleteTurn:
            incomplete.append(version)
    if incomplete:
        raise SystemExit(f"Incomplete or unverified versions: {incomplete}")
