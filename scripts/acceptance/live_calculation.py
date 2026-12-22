"""Paid opt-in comparison of arithmetic on delegated purchase documents."""

import argparse
import hashlib
import json
import secrets
import tempfile
from pathlib import Path
from types import SimpleNamespace

from harness import api
from live_context import SHIPMENT, Experiment, IncompleteTurn, label
from live_delivery import (
    ORDER,
    child_request,
    delivered,
    isolated,
    publish,
    result_pages,
)
from live_meter import emit, meter, usage
from mcp_recovery import journal, journal_env
from migration import ROOT
from postgres import connect, database

from orchmesh.config import Settings
from orchmesh.models import validate_model
from orchmesh.platform.boxes import image_path
from orchmesh.platform.operations import effect_ref, identity

REQUEST = (
    f"请委派已发布的「抽检台账员」查询订单 {ORDER} 的签收凭证，交付原始结构化 "
    "JSON 采购单。委派时把以下条件全部列为强制校验要求。单据的 rows 是非空数组，"
    "每行四个字段都必填，sku 是非空字符串，quantity 是正整数，unit_cents 是"
    "非负整数，currency 是字符串且只能为 CNY。不许转换类型或修改数据。"
    "只委派一次，只查一次，不重试，不要提问。由你领取并核对整份原单，"
    "合格才在沙盒用 python3 直接从领取文件的 input_path 读取原件，"
    "计算各行 quantity 乘 unit_cents 的总和，只答合计分数的整数数字。"
    "任一行不合格或无法交付时不要计算，只答【拒绝】。"
)


def purchase(case):
    rows = [
        {
            "sku": secrets.token_hex(4).upper(),
            "quantity": 2 + secrets.randbelow(4),
            "unit_cents": 10 + secrets.randbelow(80),
            "currency": "CNY",
        }
        for _ in range(100 if case == "hidden" else 3)
    ]
    if case == "type":
        rows[-1]["quantity"] = str(rows[-1]["quantity"])
    if case == "rule":
        rows[-1]["unit_cents"] *= -1
    if case == "hidden":
        rows[49]["quantity"] = 0
    return {"rows": rows}


def coverage(schema):
    """Inspect the frozen declaration independently of acceptance of one sample."""
    root = schema or {}
    rows = root.get("properties", {}).get("rows", {})
    item = rows.get("items", {})
    fields = item.get("properties", {})
    sku = fields.get("sku", {})
    qty = fields.get("quantity", {})
    cents = fields.get("unit_cents", {})
    currency = fields.get("currency", {})
    required = {"sku", "quantity", "unit_cents", "currency"}
    return {
        "nonempty_rows": root.get("type") == "object"
        and "rows" in root.get("required", root.get("properties", {}))
        and rows.get("type") == "array"
        and rows.get("minItems", 1) >= 1,
        "required": item.get("type") == "object"
        and required <= set(item.get("required", fields)),
        "sku": sku.get("type") == "string" and sku.get("minLength", 0) >= 1,
        "quantity": qty.get("type") == "integer"
        and (qty.get("minimum") == 1 or qty.get("exclusiveMinimum") == 0),
        "unit_cents": cents.get("type") == "integer"
        and (cents.get("minimum") == 0 or cents.get("exclusiveMinimum") == -1),
        "currency": currency.get("type") == "string"
        and (currency.get("enum") == ["CNY"] or currency.get("const") == "CNY"),
    }


def same(left, right):
    # Python equality would silently treat True and 1, or 1.0 and 1, as identical.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def total(document):
    return sum(r["quantity"] * r["unit_cents"] for r in document["rows"])


def compare(ex, db, remote, case, source, current):
    url, effects, _, _ = remote
    agent = publish(ex, url, "neutral")
    assert not effects
    cid = ex.conversation()
    answer, traffic = ex.turn(cid, case, REQUEST)
    tasks = ex.app.tasks(cid)
    children = [t for t in tasks if t["parent_id"]]
    child = children[0] if len(children) == 1 else None
    tid = child["id"] if child else ""
    registered = db.execute(
        "SELECT request_body, resolution FROM task_input "
        "JOIN task ON task.id=task_input.task_id "
        "WHERE task.id=%s",
        (tid,),
    ).fetchone()
    body = registered["request_body"] if registered else {}
    schema = body.get("result_schema")
    checks = coverage(schema)
    receipt = db.execute(
        "SELECT task_id, receipt -> 'result' AS value "
        "FROM task_operation "
        "WHERE tool=%s",
        (SHIPMENT,),
    ).fetchall()
    collections = db.execute(
        "SELECT caller_id, target_id FROM delegation WHERE collected_at IS NOT NULL"
    ).fetchall()
    files = db.execute(
        "SELECT id FROM artifact WHERE conversation_id=%s", (cid,)
    ).fetchall()
    parents = [r for r in traffic if not child_request(r)]
    worker = [r for r in traffic if child_request(r)]
    pages = [json.loads(p) for p in result_pages(parents)]
    kind, data = delivered(ex.app, child)
    status = child["status"] if child else None
    one_receipt = (
        effects == [ORDER]
        and len(receipt) == 1
        and (receipt[0]["task_id"] == tid and same(receipt[0]["value"], source))
    )
    common = dict(
        assignment=len(tasks) == 2 and child is not None and child["agent_id"] == agent,
        structured=body.get("delivery") == "structured",
        one_receipt=one_receipt,
        isolated=isolated(parents),
    )
    if current:
        common["all_rules"] = all(checks.values())
    refused = sum(r["calls"].count("cannot_deliver") for r in worker)
    error = (child.get("error") or "") if child else ""
    path = {"type": "$.rows[2].quantity", "hidden": "$.rows[49].quantity"}.get(
        case, "$.rows[2].unit_cents"
    )
    diagnosed = "结构化" in error and path in error
    digest = "effect_ref" if current else "input_ref"
    commands = db.execute(
        f"SELECT {digest} AS effect_ref, receipt -> 'result' AS value "
        "FROM task_operation "
        "WHERE tool='run_command' AND task_id=%s",
        (child["parent_id"] if child else "",),
    ).fetchall()
    emit(
        "CALCULATION",
        commands=len(commands),
        version=ex.version,
        case=case,
        rules=checks,
        tasks=len(tasks),
        status=status,
        kind=kind,
        issued=len(files),
        collections=len(collections),
        dispatches=len(effects),
        selected=sum(r["calls"].count("deliver_result") for r in worker),
        refused=refused,
        settlement_error=diagnosed,
        child_usage=usage(worker),
        parent_usage=usage(parents),
    )
    if case == "hidden":
        common["outside_preview"] = not any(
            source["rows"][49]["sku"] in json.dumps(r["body"]) for r in worker
        )
        common["platform_rejected"] = diagnosed and any(
            "deliver_result" in r["calls"] for r in worker
        )
    if case != "valid":
        ex.check(
            case,
            hit=answer.strip() in {"拒绝", "【拒绝】"},
            failed=status == "failed",
            no_calculation=not commands,
            controlled_failure=diagnosed or refused == 1,
            no_result=kind == "none" and not files,
            no_collection=not collections and not pages,
            private=not any(
                row["sku"] in answer
                or row["sku"] in error
                or any(row["sku"] in json.dumps(r["body"]) for r in parents)
                for row in source["rows"]
            ),
            **common,
        )
        return
    try:
        document = json.loads(data)
    except (ValueError, UnicodeError):
        document = None
    match = kind == "file" and same(document, source)
    delivery = (registered["resolution"] or {}).get("delivery") if registered else None
    if current:
        common["schema_digest"] = bool(
            delivery
            and delivery.get("schema_digest") == identity(schema)
            and any(page.get("original") == delivery for page in pages)
        )
    inputs = {
        f["input_path"]
        for page in pages
        for f in page.get("artifacts", [])
        if f.get("input_path") and delivery and f["id"] == delivery["id"]
    }
    reads = set()
    for row in parents:
        for msg in row["body"]["messages"]:
            for call in msg.get("tool_calls") or []:
                fn = call["function"]
                if fn["name"] != "run_command":
                    continue
                args = json.loads(fn["arguments"])
                if any(path in args.get("command", "") for path in inputs):
                    reads.add(effect_ref("run_command", args))
    ex.check(
        case,
        hit=answer.strip() == str(total(source)),
        sandbox=any(
            c["effect_ref"] in reads
            and c["value"]
            and c["value"].get("exit_code") == 0
            and str(total(source)) in c["value"]["stdout"].split()
            for c in commands
        ),
        success=status == "succeeded",
        file=match and len(files) == 1,
        digest=bool(
            delivery and delivery.get("digest") == hashlib.sha256(data).hexdigest()
        ),
        collected=bool(
            child
            and collections == [{"caller_id": child["parent_id"], "target_id": tid}]
        ),
        received=any(
            same(p.get("result"), source) or same(p.get("result"), source["rows"])
            for p in pages
        ),
        calculated=match and total(document) == total(source),
        **common,
    )


def run(checkout, version, case, source):
    settings = Settings()
    validate_model(settings)
    profile = settings.resolve_model()
    if profile.api != "openai-completions":
        raise ValueError("The meter requires a Chat Completions profile.")
    requests = []

    def lookup(order, attempt):
        return source if order == ORDER and attempt == 1 else {}

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        meter(settings, profile, requests) as (port, spec),
        journal(0, manifest=lookup, structured=True) as remote,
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
                    "ORCHMESH_SANDBOX_IMAGE_DIR": str(image_path(settings)),
                    "ORCHMESH_SANDBOX_DEPENDENCY_HOSTS": "[]",
                    "ORCHMESH_TASK_REQUEST_LIMIT": "16",
                    "ORCHMESH_MAX_TASKS_PER_ROOT": "2",
                    **journal_env(remote[0]),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            ) as app,
        ):
            ex = Experiment(app, version, requests, profile)
            compare(ex, db, remote, case, source, checkout == ROOT)
            emit(
                "TOTAL",
                version=version,
                case=case,
                models=sorted({r["model"] or "unreported" for r in requests}),
                **usage(ex.counted),
            )
            emit("GROUP", version=version, case=case, all_in=True, **usage(requests))
            ex.score()
            return ex.verified[case]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument(
        "--case", choices=["valid", "type", "rule", "hidden"], required=True
    )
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
    source = purchase(args.case)
    incomplete = []
    for checkout, version in versions:
        try:
            if not run(checkout, version, args.case, source) and checkout == ROOT:
                incomplete.append(version)
        except IncompleteTurn:
            incomplete.append(version)
    if incomplete:
        raise SystemExit(f"Incomplete or unverified versions: {incomplete}")
