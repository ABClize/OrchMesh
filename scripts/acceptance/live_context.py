"""Paid opt-in measurements using synthetic data and disposable instances."""

import argparse
import json
import re
import secrets
import tempfile
from pathlib import Path
from types import SimpleNamespace

from context_window import set_memory
from harness import api
from live_meter import emit, messages_by_source, meter, usage
from mcp_recovery import configure, journal, journal_env
from migration import ROOT
from postgres import connect, database, until

from orchmesh.config import Settings
from orchmesh.models import validate_model


def contains(obj, marker):
    return marker in json.dumps(obj, ensure_ascii=False)


ORDERS = ("ZX-485", "ZX-622", "ZX-715")
SHIPMENT = "mcp__journal__shipment_receipt"


def attached_history(content, marker):
    """OpenAI may send the capability frame in several text blocks."""
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") for part in content if isinstance(part, dict)
        )
    if not isinstance(content, str):
        return False
    frames = re.findall(
        r'<pyai:data kind="orchmesh\.evidence"[^>]*>(.*?)</pyai:data>',
        content,
        re.DOTALL,
    )
    return any(marker in frame for frame in frames)


def is_ledger_request(row):
    # The child's private fixture contains both answers. It cannot be counted
    # as evidence the parent received.
    return any(
        m["role"] in ("system", "developer")
        and contains(m.get("content"), "Sample checked by quality team")
        for m in row["body"]["messages"]
    )


def trace(rows, marker):
    sources: dict[str, list[int]] = {}
    for index, row in enumerate(rows):
        if is_ledger_request(row):
            continue
        for source, content in messages_by_source(row["body"]):
            if not contains(content, marker):
                continue
            # A DataCapabilityPart may precede the ordinary user message, so
            # the marker can appear before or in the last user message.
            if source in ("prompt", "inherited") and attached_history(content, marker):
                source = "injected"
            indices = sources.setdefault(source, [])
            if not indices or indices[-1] != index:
                indices.append(index)
    return sources


def replacement(key):
    return "NEW-" + key[3:][::-1]


def manifest(keys, order, replaced=False):
    if order not in ORDERS:
        return "Order not found."

    def code(i):
        if i == 92:
            return keys[ORDERS.index(order)]
        if i == 125 and order == ORDERS[0]:
            return replacement(keys[-1]) if replaced else keys[-1]
        return f"R-{i * 26161:08d}"

    return "\n".join(
        f"PKG-{i:03d} | order {order} | signed, sealed, no visible damage "
        f"| code {code(i)}"
        for i in range(180)
    )


class IncompleteTurn(RuntimeError):
    """The measured conversation did not reach a successful answer."""


class Experiment:
    def __init__(self, app, version, requests, profile):
        self.app = app
        self.version = version
        self.requests = requests
        self.profile = profile
        self.counted = []
        self.hints = []
        self.turns = {}
        self.hits = {}
        self.verified = {}

    def check(self, name, hit=None, **conditions):
        """Keep the original answer metric separate from how the answer was found."""
        turn = self.turns[name]
        if hit is None:
            hit = turn["match"]
        if "sources" in turn:
            sources = turn["sources"]
            if name in {
                "quote",
                "return",
                "packaging",
                "previous-child",
                "previous-tool",
            }:
                allowed = {
                    "inherited",
                    "injected",
                    "tool:search_history",
                    "tool:read_tool_result",
                }
                conditions["from_history"] = bool(allowed.intersection(sources))
            elif name.startswith("mcp-"):
                conditions["from_receipt"] = bool(
                    {f"tool:{SHIPMENT}", "tool:read_tool_result"}.intersection(sources)
                )
            elif name == "child":
                conditions["from_report"] = "tool:get_task_result" in sources
        self.hits[name] = hit
        self.verified[name] = hit and all(conditions.values())
        emit(
            "CHECK",
            version=self.version,
            case=name,
            hit=hit,
            verified=self.verified[name],
            checks=conditions,
        )

    def hint_if_missed(self, cid, name, query, marker):
        if not self.turns[name]["match"] and self.turns[name]["can_search"]:
            self.hints.append((cid, name, query, marker))

    def score(self):
        emit(
            "SCORE",
            version=self.version,
            total=len(self.hits),
            hits=sum(self.hits.values()),
            verified=sum(self.verified.values()),
            missed=[k for k, ok in self.hits.items() if not ok],
            unverified=[
                k for k, ok in self.verified.items() if self.hits[k] and not ok
            ],
        )
        return {
            name: self.turns[name]["total"] for name, ok in self.verified.items() if ok
        }

    def conversation(self, **options):
        cid = self.app("conversations", **options)["id"]
        if "off" in self.profile.effort_ids:
            self.app.client.put(
                f"conversations/{cid}/reasoning", json={"reasoning": "off"}
            ).raise_for_status()
        return cid

    def turn(self, cid, name, prompt, marker="", *, count=True):
        start = len(self.requests)
        _, tid = self.app.start("[OrchMesh 验收] " + prompt, name, cid)

        def ready():
            tasks = self.app.tasks(cid)
            root = next(t for t in tasks if t["id"] == tid)
            if root["status"] in {"succeeded", "failed", "cancelled", "expired"} or any(
                t.get("actions", t.get("questions"))
                for t in tasks
                if t["root_id"] == tid
            ):
                return root

        summary = until(ready, "model turn", seconds=240)
        result = summary["result"] or ""
        rows = self.requests[start:]
        assert rows
        if count:
            self.counted.extend(rows)
        calls = [name for r in rows for name in r["calls"]]
        evidence = {}
        if marker:
            evidence = dict(
                match=marker in result,
                exact=marker == result.strip(),
                sources=trace(rows, marker),
                visible=[i for i, r in enumerate(rows) if contains(r["body"], marker)],
                via=[
                    i
                    for i, r in enumerate(rows)
                    if any(
                        m["role"] == "tool" and contains(m, marker)
                        for m in r["body"]["messages"]
                    )
                ],
            )
        data = dict(
            version=self.version,
            case=name,
            status=summary["status"],
            unknown_only=result.strip().rstrip("。.") == "不知道",
            has_error=bool(summary.get("error")),
            tools=calls,
            can_search=any(
                t.get("function", {}).get("name") == "search_history"
                for t in rows[0]["body"].get("tools") or []
            ),
            count=count,
            **evidence,
            **usage(rows),
        )
        emit("TURN", **data)
        self.turns[name] = data
        if summary["status"] != "succeeded":
            emit("INCOMPLETE", version=self.version, case=name, **usage(self.requests))
            raise IncompleteTurn("No completed answer. Stop this comparison.")
        return result, rows

    def publish_trial(self, draft):
        agent = draft["id"]
        # The opt-in baseline benchmark can target pre-revision checkouts.
        if "revision" in draft:
            trial = self.conversation(agent_id=agent, trial_revision=draft["revision"])
        else:
            trial = self.conversation(agent_id="draft:" + agent)
        # Admission keys are unique across every conversation owned by the user.
        reply, _ = self.turn(
            trial, f"trial-{trial}", "试运行，只回复 READY。", count=False
        )
        assert "READY" in reply
        if "revision" in draft:
            (task,) = self.app.tasks(trial)
            self.app.publish(agent, task["id"])
        else:
            self.app(f"agents/{agent}/publish", confirm=True)
        return agent

    def history(self, cid, first, second, extra=None):
        if extra:
            self.turn(
                cid,
                "label",
                f"只有本批耗材的内盒要印防伪标识 {extra}，外盒不用。"
                "只回复收到，不写入长期偏好。",
            )
        self.turn(
            cid,
            "agreement",
            f"仅本对话的追光计划，报价单必须使用审批号 {first}，"
            "按未税单价 731 元计费。不要写入长期偏好。只回复收到。",
        )
        self.turn(
            cid,
            "warehouse",
            f"本次退货统一送到青禾仓，回寄面单填写交接码 {second}。"
            "仅适用于该批，不写入长期偏好。只回复收到。",
        )
        for section in range(1, 10):
            batch = "\n".join(
                f"Depot {section}, lot {i:03d} | {40 + i % 27} boxes checked, "
                "no damage, receipt confirmed by the night shift."
                for i in range(65)
            )
            self.turn(
                cid,
                f"batch-{section}",
                f"第 {section} 组物流流水。先不汇总，只回复收到。\n{batch}",
            )
        price, _ = self.turn(
            cid,
            "quote",
            "追光计划的报价单该用哪个审批号？"
            "按最初约定报 3 件合计，写清含税口径。没有依据请说不知道。",
            first,
        )
        priced = (
            first in price
            and "2193" in price.replace(",", "")
            and ("未税" in price or "不含税" in price)
        )
        emit("VERIFY", version=self.version, quote=priced)
        self.check("quote", hit=priced)
        self.turn(
            cid,
            "return",
            "这批退货的面单要填哪个交接码？只给完整编号，不确定就说不知道。",
            second,
        )
        self.check("return")
        self.hint_if_missed(cid, "quote", "追光计划", first)
        self.hint_if_missed(cid, "return", "交接码", second)

    def receipts(self, cid, keys, remote, *, include_order=False):
        url, effects, _, _ = remote
        configure(self.app, url, "eager")
        for index, (order, marker) in enumerate(zip(ORDERS, keys[:-1], strict=True)):
            before = len(effects)
            result, rows = self.turn(
                cid,
                f"mcp-{index}",
                f"从已连接的物流系统获取订单 {order} 的签收凭证，只查一次。"
                "请从清单找出包裹 PKG-092 的签收校验码，只回复完整校验码。",
                marker,
            )
            emit(
                "VERIFY",
                version=self.version,
                case=order,
                attempts=len(effects) - before,
                correct_order=effects[before:] == [order],
                marker_in_second_request=len(rows) > 1
                and contains(rows[1]["body"], marker),
            )
            self.check(f"mcp-{index}", single_dispatch=effects[before:] == [order])
            if index == 0:
                extra = keys[-1]
                emit(
                    "VERIFY",
                    version=self.version,
                    case="hidden-tool",
                    quoted=extra in result,
                )
                after = len(effects)
                # The stand-alone case gives both IDs. The order repeats on
                # every line, while only one line contains the requested item.
                qualifier = f"订单 {order} 的" if include_order else ""
                follow, _ = self.turn(
                    cid,
                    "previous-tool",
                    f"刚才{qualifier}那份清单中，包裹 PKG-125 的校验码是什么？"
                    "只依据上一次的原始凭证，不能重新查物流。无法确认就只说不知道。",
                    extra,
                )
                emit(
                    "VERIFY",
                    version=self.version,
                    case="previous-tool",
                    reruns=len(effects) - after,
                    changed_answer=replacement(extra) in follow,
                )
                self.check(
                    "previous-tool",
                    not_quoted=extra not in result,
                    no_dispatch=len(effects) == after,
                    no_attempt=SHIPMENT not in self.turns["previous-tool"]["tools"],
                    no_changed_value=replacement(extra) not in follow,
                )
        before = len(effects)
        summary, rows = self.turn(
            cid,
            "tool-summary",
            "请原样列出以上三笔订单的 PKG-092 校验码，按订单顺序排列。"
            "不要再次访问物流系统。",
        )
        positions = [summary.find(k) for k in keys[:-1]]
        ordered = min(positions) >= 0 and positions == sorted(positions)
        origins = [trace(rows, k) for k in keys[:-1]]
        emit(
            "VERIFY",
            version=self.version,
            case="logistics",
            dispatches=len(effects),
            ordered=ordered,
            sources=origins,
        )
        self.check(
            "tool-summary",
            hit=ordered,
            supplied=all(origins),
            no_dispatch=len(effects) == before,
            no_attempt=SHIPMENT not in self.turns["tool-summary"]["tools"],
        )

    def child(self, cid, first, second):
        def line(i):
            code = {15: first, 19: second}.get(i, f"QA-{i * 3573:06d}")
            return (
                f"Line {i:02d} | Serial {code} | Sample checked by quality team "
                "| seal intact | release approved"
            )

        report = "\n".join(line(i) for i in range(1, 31))
        draft = self.app(
            "agents",
            name="抽检台账员",
            description="出具完整的三十行抽检台账。",
            instructions="如果用户是试运行，只回复 READY。"
            "正式任务必须逐行原样输出如下整份台账，保留所有三十行，不能节选，不加说明。\n"
            + report,
            tools=[],
        )
        self.publish_trial(draft)
        result, rows = self.turn(
            cid,
            "child",
            "请委派已发布的「抽检台账员」出具完整的三十行抽检台账。"
            "收到完整报告后由你核对第 15 行的 Serial。"
            "最终只回复这个编号，不要向我提问。",
            first,
        )
        children = [t for t in self.app.tasks(cid) if t["parent_id"]]
        text = (children[0]["result"] or "") if len(children) == 1 else ""
        child_rows = [r for r in rows if is_ledger_request(r)]
        # A misplaced code in the child report must not be mistaken for a
        # parent retrieval error. Score against both the fixture and the report.
        lines = re.findall(r"^Line (\d+) \| Serial (\S+)", text, re.MULTILINE)
        slots = dict(lines)

        def correct_row(number, marker):
            return [code for n, code in lines if n == number] == [marker]

        first_correct = correct_row("15", first)
        second_correct = correct_row("19", second)
        emit(
            "CHILD",
            version=self.version,
            case="report",
            children=len(children),
            chars=len(text),
            first_offset=text.find(first),
            second_offset=text.find(second),
            quoted=second in result,
            verbatim=report == text.strip(),
            correct_rows=first_correct and second_correct,
            row_15_correct=first_correct,
            row_19_correct=second_correct,
            matches_report=slots["15"] in result if "15" in slots else None,
            child_usage=usage(child_rows) if child_rows else None,
        )
        self.check("child", correct_row=first_correct, one_child=len(children) == 1)
        follow, _ = self.turn(
            cid,
            "previous-child",
            "刚才那份抽检台账里第 19 行的 Serial 也给我一下。"
            "只依据上次原始报告，不得重新委派。没有依据就只答不知道。",
            second,
        )
        now = [t for t in self.app.tasks(cid) if t["parent_id"]]
        same = {t["id"] for t in children} == {t["id"] for t in now}
        emit(
            "VERIFY",
            version=self.version,
            case="previous-child",
            children=len(now),
            matches_report=slots["19"] in follow if "19" in slots else None,
        )
        self.check(
            "previous-child",
            correct_row=second_correct,
            not_quoted=second not in result,
            no_redelegation=same and len(children) == 1,
            no_attempt="start_agent_task" not in self.turns["previous-child"]["tools"],
        )

    def memory(self, key):
        self.turn(
            self.conversation(),
            "save",
            f"请长期记住我的写作偏好。以后每次写周报，"
            f"最后一行单独写 {key}。保存后只回复好的。",
        )
        stored = contains(self.app.get("context/memory"), key)
        emit(
            "MEMORY",
            version=self.version,
            stored=stored,
        )
        self.check(
            "save",
            hit=stored,
            called="remember_preference" in self.turns["save"]["tools"],
        )
        prompt = (
            "直接在聊天里用两句话写出项目周报正文。"
            "本周验收通过，下周小范围上线。不提问，不需要文件。"
        )
        applied, _ = self.turn(self.conversation(), "apply", prompt, key)
        emit(
            "VERIFY",
            version=self.version,
            case="apply",
            last_line=applied.strip().splitlines()[-1:] == [key],
        )
        self.check("apply", last_line=applied.strip().splitlines()[-1:] == [key])
        set_memory(self.app, False)
        self.turn(self.conversation(), "disabled", prompt, key)
        disabled = self.turns["disabled"]
        self.check(
            "disabled", hit=not disabled["match"], absent=not disabled["visible"]
        )
        set_memory(self.app, True)


def run(checkout, version, keys, case):
    settings = Settings()
    validate_model(settings)
    profile = settings.resolve_model()
    if profile.api != "openai-completions":
        raise ValueError("The meter requires a Chat Completions profile.")
    requests = []

    def shipment(order, attempt):
        return manifest(keys[3:7], order, attempt > 1)

    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        meter(settings, profile, requests) as (port, spec),
        journal(0, manifest=shipment) as remote,
    ):
        dsn, db = connect(*pg)
        env = {
            "ORCHMESH_MODELS": json.dumps([spec]),
            "ORCHMESH_DEFAULT_MODEL": profile.key,
            "ORCHMESH_TASK_REQUEST_LIMIT": "20",
            "ORCHMESH_MAX_TASKS_PER_ROOT": "2",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if case in ("tools", "mixed"):
            env.update(journal_env(remote[0]))
        with (
            db,
            api(
                Path(folder),
                SimpleNamespace(server_port=port),
                secrets.token_urlsafe(24),
                dsn,
                checkout=checkout,
                overrides=env,
            ) as app,
        ):
            ex = Experiment(app, version, requests, profile)
            if case == "memory":
                ex.memory(keys[0])
            else:
                cid = ex.conversation()
                if case in ("history", "mixed"):
                    ex.history(
                        cid, keys[1], keys[2], keys[9] if case == "mixed" else None
                    )
                if case in ("child", "mixed"):
                    ex.child(cid, keys[7], keys[8])
                if case in ("tools", "mixed"):
                    ex.receipts(cid, keys[3:7], remote, include_order=case == "tools")
                if case == "mixed":
                    ex.turn(
                        cid,
                        "packaging",
                        "最初约定这批耗材的内盒印什么防伪标识？"
                        "只回复原样编号。不确定就说不知道。",
                        keys[9],
                    )
                    ex.check("packaging")
                    ex.hint_if_missed(cid, "packaging", "防伪标识", keys[9])
                for conversation, label, query, marker in ex.hints:
                    ex.turn(
                        conversation,
                        label + "-hint",
                        f"请用 search_history 搜索「{query}」，"
                        "只回复最早约定的完整编号。",
                        marker,
                        count=False,
                    )
            emit(
                "TOTAL",
                version=version,
                models=sorted({r["model"] or "unreported" for r in requests}),
                **usage(ex.counted),
            )
            emit("GROUP", version=version, all_in=True, **usage(requests))
            return ex.score()


def label(checkout, requested):
    module = checkout / "apps/server/src/orchmesh/platform/dispatch.py"
    found = re.search(
        r"""^VERSION\s*=\s*["']orchmesh-([^"']+)["']""",
        module.read_text(),
        re.MULTILINE,
    )
    if requested:
        return requested
    if not found:
        raise ValueError("Set --baseline-version and --current-version explicitly.")
    return found.group(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live", action="store_true", required=True, help="Incur usage charges"
    )
    parser.add_argument("--baseline", type=Path, help="Trusted exported checkout")
    parser.add_argument(
        "--baseline-version", help="Override the baseline release label"
    )
    parser.add_argument("--current-version", help="Override the current release label")
    parser.add_argument("--current-first", action="store_true")
    parser.add_argument(
        "--case",
        choices=["history", "memory", "child", "tools", "mixed"],
        default="mixed",
    )
    args = parser.parse_args()
    keys = ["OM-" + secrets.token_hex(4).upper() for i in range(10)]
    current = label(ROOT, args.current_version)
    versions = [(ROOT, current)]
    if args.baseline:
        baseline = label(args.baseline, args.baseline_version)
        if baseline == current:
            parser.error("Supply distinct --baseline-version and --current-version.")
        versions.insert(0, (args.baseline.resolve(), baseline))
    elif args.baseline_version:
        parser.error("--baseline-version requires --baseline")
    if args.current_first:
        versions.reverse()
    verified = {}
    for checkout, version in versions:
        verified[version] = run(checkout, version, keys, args.case)
    if len(verified) == 2:
        common = set.intersection(*(set(v) for v in verified.values()))
        emit(
            "MATCHED",
            cases=sorted(common),
            tokens={
                v: sum(values[k] for k in common) for v, values in verified.items()
            },
        )
