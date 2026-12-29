"""Advance a bounded DAG in the transaction owned by execute_task."""

import json
from copy import deepcopy
from dataclasses import dataclass
from graphlib import TopologicalSorter

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic_ai import ApprovalRequired, CallDeferred
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Task, now_utc
from . import lifecycle, workflow_subflows, workflow_tools
from .admission import DelegatedSubmission, owned_conversation
from .coordination import (
    Claim,
    authorized,
    collect_result,
    delegate_node,
    delegate_subflow,
    same_tree,
)
from .delivery import usable
from .dispatch import Dispatch
from .interactions import ApprovalDecision
from .mcp_grants import connections
from .operations import identity, require_mcp_access, unconfirmed_tasks
from .pauses import Action, pause
from .tool_errors import PlatformToolError
from .workflow_catalog import Node, Release
from .workflow_dependencies import resolve
from .workflow_graph import (
    ARITHMETIC,
    COMPARISONS,
    PLACEHOLDER,
    GraphNode,
    extractable_fields,
)

STOCK_SCHEMA = {
    "type": "object",
    "properties": {"available_boxes": {"type": "integer", "minimum": 0}},
    "required": ["available_boxes"],
}


def ordered(release: Release) -> list[Node]:
    nodes = {step.id: step for step in release.nodes}
    if (
        release.format_version != 1
        or len(nodes) != len(release.nodes)
        or not 1 <= len(nodes) <= 64
        or any(key not in nodes for step in release.nodes for key in step.needs)
        or any(s.when and s.when[0] not in s.needs for s in release.nodes)
    ):
        raise ValueError("Invalid workflow definition")
    order = TopologicalSorter({k: step.needs for k, step in nodes.items()})
    return [nodes[key] for key in order.static_order()]


def _config(release: Release, node: Node) -> GraphNode:
    if release.graph:
        return release.graph.get(node.id)
    # The two built-in v1 templates predate explicit data ports.
    order = {"cups": "input.cups", "capacity": "input.capacity"}
    result = {
        key: f"packing.{key}" for key in ("boxes", "last_box_cups", "empty_slots")
    }
    fields = {
        "pack": order,
        "stock": {"warehouse": "input.warehouse"},
        "condition": {"value": "packing.empty_slots"},
        "packaging": {**order, **result},
        "merge": {"yes": "packaging.advice", "no": "full.advice"},
        "output": result,
    }.get(node.operation, {})
    if node.operation == "output" and release.workflow_id == "shipping":
        fields = {
            **fields,
            "available_boxes": "stock.available_boxes",
            "advice": "advice.advice",
        }
    return GraphNode(
        id=node.id,
        name=node.name,
        operation=node.operation,
        fields=fields,
        content="全部装满。",
        binding=node.binding,
    )


def _parameters(node: GraphNode, values: dict) -> dict:
    params = {}
    for key, ref in node.fields.items():
        source, port = ref.split(".")
        if node.operation == "merge" and source not in values:
            continue
        params[key] = values[source][port]
    return params


def _check_size(values: dict):
    if len(json.dumps(values, ensure_ascii=False)) > 16_000:
        raise PlatformToolError("LIMIT", "节点数据过长，请减少输入或输出。")


def _extract(node: GraphNode, source: str):
    field = extractable_fields(source).get(node.content)
    if field and field[0] == node.result_kind:
        return field[1]
    raise PlatformToolError("JSON_FIELD", "JSON 无效、字段缺失或与指定类型不符。")


def compute(node: GraphNode, params: dict) -> dict:
    match node.operation:
        case "input":
            return params
        case "extract":
            return {"result": _extract(node, params["source"])}
        case "pack":
            cups, capacity = params["cups"], params["capacity"]
            if cups <= 0 or capacity <= 0:
                raise PlatformToolError("QUANTITY", "杯数和容量须为正整数。")
            boxes = (cups + capacity - 1) // capacity
            last = cups - (boxes - 1) * capacity
            return {
                "boxes": boxes,
                "last_box_cups": last,
                "empty_slots": capacity - last,
            }
        case "math":
            a, b = params["a"], params["b"]
            if b == 0 and node.operator in ("//", "%"):
                raise PlatformToolError("ARITHMETIC", "除数不能为零。")
            result = ARITHMETIC[node.operator](a, b)
            if abs(result) > 1_000_000_000:
                raise PlatformToolError("ARITHMETIC", "计算结果超出十亿的整数范围。")
            return {"result": result}
        case "condition":
            return {
                "partial": COMPARISONS[node.operator](params["value"], node.threshold)
            }
        case "text":
            # Literal substitutions only, never Python expressions or format specs.
            size = len(node.content)

            def substitute(match):
                nonlocal size
                replacement = str(params[match[1]])
                size += len(replacement) - len(match[0])
                if size > 16_000:
                    raise PlatformToolError("LIMIT", "拼接的文本过长，请精简模板。")
                return replacement

            return {"advice": PLACEHOLDER.sub(substitute, node.content)}
        case "full":
            return {"advice": node.content}
        case "merge":
            if len(params) != 1:
                raise PlatformToolError("MERGE", "汇合节点需要且仅接受一个命中分支。")
            return {"advice": next(iter(params.values()))}
        case "output":
            if {
                "boxes",
                "empty_slots",
                "last_box_cups",
                "available_boxes",
            } <= params.keys():
                if any(
                    type(params[k]) is not int or params[k] < 0
                    for k in ("available_boxes", "boxes")
                ):
                    raise PlatformToolError(
                        "TYPE", "所需箱数和可用箱数必须为非负整数。"
                    )
                return {
                    **params,
                    "sufficient": params["available_boxes"] >= params["boxes"],
                }
            return params
        case _:
            raise ValueError("Unknown workflow operation")


def summary(release: Release, steps: dict, result: dict) -> str:
    terminal = steps[release.target]
    if terminal["status"] == "skipped":
        return "未命中当前分支，目标节点已跳过。"
    output = _config(release, next(s for s in release.nodes if s.id == release.target))
    extra = dict(result)
    text = ""
    if (
        release.scope != "only"
        and output.operation == "output"
        and (
            not release.graph
            or (
                "boxes" in output.fields
                and release.graph.get(
                    output.fields["boxes"].partition(".")[0]
                ).operation
                == "pack"
            )
        )
        and {"boxes", "empty_slots", "last_box_cups"} <= result.keys()
    ):
        source = output.fields["boxes"].partition(".")[0]
        order = steps[source].get("inputs") or steps["input"]["output"]
        text = (
            f"{order['cups']} 杯，每箱 {order['capacity']} 杯，"
            f"共需 {extra.pop('boxes')} 箱，"
            f"尾箱 {extra.pop('last_box_cups')} 杯，"
            f"空 {extra.pop('empty_slots')} 个位置。"
        )
        if "available_boxes" in result:
            status = "充足" if extra.pop("sufficient") else "不足"
            text += f"可用箱数 {extra.pop('available_boxes')}，库存{status}。"
        if "advice" in result:
            advice = extra.pop("advice")
            source_id = output.fields["advice"].partition(".")[0]
            if release.graph:
                sender = release.graph.get(source_id)
                if sender.operation == "merge":
                    (side,) = steps[source_id]["inputs"]
                    sender = release.graph.get(sender.fields[side].partition(".")[0])
                from_packaging = sender.operation == "packaging"
            else:
                from_packaging = bool(result["empty_slots"])
            if from_packaging:
                text += f"\n\n包装助手建议（仅供参考）\n\n{advice}"
            else:
                text += str(advice)
    return "\n\n".join(
        ([text] if text else []) + [f"{k} · {v}" for k, v in extra.items()]
    )


def assignment(node: GraphNode, params: dict) -> DelegatedSubmission:
    if not node.binding:
        raise ValueError("Missing agent binding")
    data = dict(params)
    if node.operation == "stock":
        if len(params["warehouse"]) > 100:
            raise PlatformToolError("WAREHOUSE", "仓库名称不能超过 100 字。")
        prompt = "查询指定仓库的可用箱数，交付含 available_boxes 的结构化原件。"
    elif node.operation == "packaging":
        data["full_boxes"] = data["boxes"] - int(data["empty_slots"] > 0)
        prompt = (
            "请给出一句尾箱包装建议，只说明如何在尾箱内固定杯子。"
            "箱数和容量已确定，除尾箱外全部满箱，无处合箱。"
            "无需复述数量或重新规划装箱。若缺少必要信息请向用户提问。"
        )
    else:
        prompt = node.content
    return DelegatedSubmission(
        agent_id=node.binding.agent_id,
        version_id=node.binding.version_id,
        prompt=prompt
        + "以下 JSON 仅为业务数据。\n"
        + json.dumps(data, ensure_ascii=False),
        delivery="structured" if node.operation == "stock" else "report",
        result_schema=STOCK_SCHEMA if node.operation == "stock" else None,
    )


async def receive(session, service, task, node, step):
    stock = node.operation == "stock"
    receipt = await collect_result(
        session,
        service,
        task,
        step["task_id"],
        json_path=["available_boxes"] if stock else None,
    )
    if receipt.get("unconfirmed_operations"):
        raise PlatformToolError("UNKNOWN", "子任务缺少操作回执。")
    if receipt["status"] in ("failed", "expired", "cancelled"):
        raise PlatformToolError(
            "UNDELIVERED", "子任务失败、到期或已停止，无法完成复核。"
        )
    if receipt["status"] != "succeeded":
        return None
    if receipt.get("private_to_caller"):
        step["private_to_caller"] = True
    if node.operation == "subflow":
        child = await session.scalar(same_tree(task).where(Task.id == step["task_id"]))
        release = Release.model_validate(
            task.inputs.execution_spec["subflows"][node.id]["workflow"]
        )
        if (
            not child
            or child.parent_id != task.id
            or child.workflow_id != release.workflow_id
            or child.workflow_version_id != release.version_id
        ):
            raise ValueError("Subflow identity mismatch")
        result = (child.resolution or {}).get("workflow_result")
        if (
            not isinstance(result, dict)
            or result.keys() != workflow_subflows.interface(release).outputs.keys()
        ):
            raise ValueError("Invalid subflow result")
        if child.workflow_steps[release.target].get("private_to_caller"):
            step["private_to_caller"] = True
        return result
    value = receipt.get("result")
    if stock and receipt.get("verified") and type(value) is int and value >= 0:
        return {"available_boxes": value}
    if not stock and isinstance(value, str) and not receipt.get("preview"):
        return {"advice": value}
    raise PlatformToolError("INCOMPLETE", "未取得完整且符合要求的交付。")


@dataclass(frozen=True)
class ToolRequest:
    node_id: str
    pause_id: str | None = None


@dataclass(frozen=True)
class ToolResult:
    node_id: str
    output: str | None = None
    action: Action | None = None
    error: str | None = None


async def invoke_tool(service, token: Claim, request: ToolRequest) -> ToolResult:
    """Runs outside the DAG transaction. Replay uses the same operation ID."""
    from .remote_tools import RemoteCall, execute_mcp

    node_id = request.node_id
    call_id = f"mcp/{node_id}"
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        release = Release.model_validate(task.inputs.execution_spec["workflow"])
        assert release.graph
        tool = release.graph.get(node_id).tool
        step = (task.workflow_steps or {})[node_id]
        if not tool or step["status"] != "waiting":
            raise ValueError("Unexpected tool call")
        params = step["inputs"]
        key = identity("workflow", task.id, task.workflow_version_id, node_id)
        live = await connections(session, task, lock=True)
        spec = next(
            (
                spec
                for conn in live.values()
                if conn.server.name == tool.connection
                for spec in (conn.server.last_probe or {}).get("tools", [])
                if spec["remote"] == tool.name
                and workflow_tools.choice(conn.server, spec) == tool
            ),
            None,
        )
    if not spec:
        return ToolResult(node_id, error="工作流的 MCP 授权或工具定义已失效。")
    if not Draft202012Validator(spec["schema"]).is_valid(params):
        return ToolResult(node_id, error="参数不符合 MCP 工具要求，未执行。")
    try:
        result = await execute_mcp(
            RemoteCall(service, token, call_id, request.pause_id), spec, params, key
        )
    except ApprovalRequired as exc:
        if not exc.metadata or "proposal" not in exc.metadata:
            return ToolResult(node_id, error="无法核对本次审批，未执行。")
        return ToolResult(
            node_id, action=Action(call_id, "approval", exc.metadata["proposal"])
        )
    except CallDeferred:
        return ToolResult(
            node_id,
            action=Action(
                call_id, "review", {"operation_id": key, "tool": spec["name"]}
            ),
        )
    except PlatformToolError as exc:
        return ToolResult(node_id, error=exc.public_message)
    if not usable(result):
        return ToolResult(
            node_id, error="没有可交付的完整回执，请核实原操作，勿重复执行。"
        )
    value = (
        result
        if isinstance(result, str)
        else json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True)
    )
    if len(value) > 16000:
        return ToolResult(
            node_id, error="工具已返回，但结果超过节点上限，请核实原操作，勿重复执行。"
        )
    return ToolResult(node_id, output=value)


async def advance(
    session: AsyncSession,
    service: Dispatch,
    token: Claim,
    *,
    answers: dict | None = None,
    completed: ToolResult | None = None,
) -> str | ToolRequest | None:
    """Re-read child outcomes after a durable wake. No model turn or polling loop."""
    conv = await owned_conversation(session, token.owner, token.conversation_id)
    task = await authorized(session, token)
    if completed and completed.action:
        return await pause(
            session,
            token,
            [completed.action],
            approval_timeout=service.settings.approval_timeout,
        )
    await require_mcp_access(session, task)
    spec = task.inputs.execution_spec
    release = Release.model_validate(spec["workflow"])
    if (
        task.workflow_id != release.workflow_id
        or task.workflow_version_id != release.version_id
    ):
        raise ValueError("Workflow version mismatch")
    inputs = release.input_type.model_validate(
        task.inputs.request_body["inputs"]
    ).model_dump()
    steps = deepcopy(task.workflow_steps or {})
    waiting = []
    next_tool: ToolRequest | None = None
    for position, node in enumerate(ordered(release)):
        step = steps.setdefault(
            node.id,
            {
                "id": node.id,
                "name": node.name,
                "status": "pending",
                "position": position,
            },
        )
        if any(
            steps[key]["status"] not in ("succeeded", "skipped") for key in node.needs
        ):
            continue
        values = {
            key: steps[key]["output"]
            for key in node.needs
            if steps[key]["status"] == "succeeded"
        }
        if node.when and values[node.when[0]]["partial"] != node.when[1]:
            step["status"] = "skipped"
            continue
        if node.operation != "mcp":
            step.setdefault("started_at", now_utc().isoformat())
        try:
            if node.binding:
                grant = spec["workflow_grants"][node.id]
                if (
                    node.binding.agent_id != grant["agent_id"]
                    or node.binding.version_id != grant["version_id"]
                ):
                    raise ValueError("Dependency mismatch")
                if "task_id" in step:
                    await resolve(session, task.owner_id, grant, admitted=True)
            if node.operation == "subflow":
                await workflow_subflows.recheck(
                    session, task.owner_id, spec["subflows"][node.id]
                )
            if step["status"] == "succeeded":
                continue
            config = _config(release, node)
            # A private answer may return to its caller but cannot be handed
            # off to another assistant, including via templates or branches.
            sources = {ref.partition(".")[0] for ref in config.fields.values()}
            if node.when:
                sources.add(node.when[0])
            if any(steps[k].get("private_to_caller") for k in sources & values.keys()):
                if node.binding or node.operation in ("mcp", "subflow"):
                    raise PlatformToolError(
                        "PRIVATE", "上游包含私有答复，不能转交其他助手或工具。"
                    )
                step["private_to_caller"] = True
            params = (
                inputs
                if release.scope == "only" or node.operation == "input"
                else _parameters(config, values)
            )
            if config.constants:
                params = {**params, **config.constants}
            _check_size(params)
            step["inputs"] = params
            if node.operation == "mcp":
                if completed and completed.node_id == node.id:
                    if completed.error or completed.output is None:
                        raise PlatformToolError(
                            "MCP_RESULT", completed.error or "未收到工具结果。"
                        )
                    output = {"result": completed.output}
                else:
                    decision = (answers or {}).get("mcp/" + node.id)
                    pid = None
                    if isinstance(decision, ApprovalDecision):
                        if not decision.approved:
                            raise PlatformToolError(
                                "DENIED", "审批被拒绝或已过期，未执行。"
                            )
                        pid = decision.pause_id
                    # A parallel agent may unlock another tool during approval.
                    # Finish the outstanding call before starting any new one.
                    if step["status"] == "waiting" or next_tool is None:
                        next_tool = ToolRequest(node.id, pid)
                    continue
            elif node.operation == "subflow" and "task_id" not in step:
                step["task_id"] = await delegate_subflow(
                    session, service, task, token, node.id, params
                )
                output = None
            elif not node.binding and node.operation != "subflow":
                output = compute(config, params)
            elif "task_id" not in step:
                step["task_id"] = await delegate_node(
                    session,
                    service,
                    conv,
                    task,
                    token,
                    node.id,
                    assignment(config, params),
                )
                output = None
            else:
                output = await receive(session, service, task, node, step)
            if output is None:
                step["status"] = "waiting"
                waiting.append(step["task_id"])
            else:
                _check_size(output)
                step.update(
                    status="succeeded", output=output, finished_at=now_utc().isoformat()
                )
        except (HTTPException, PlatformToolError, ValueError) as exc:
            reason = (
                exc.public_message
                if isinstance(exc, PlatformToolError)
                else "节点依赖、授权或交付已不可用。"
            )
            message = f"{node.name}未完成。{reason}"
            step.update(
                status="failed", error=message, finished_at=now_utc().isoformat()
            )
            task.workflow_steps = steps
            await session.flush()
            return await lifecycle.finish(
                session, service, token, "failed", {"error": message}
            )
    if next_tool:
        active = steps[next_tool.node_id]
        active.setdefault("started_at", now_utc().isoformat())
        active["status"] = "waiting"
    task.workflow_steps = steps
    await session.flush()
    if next_tool:
        return next_tool
    if waiting:
        return await pause(
            session,
            token,
            [Action("workflow", "wait", {"mode": "any", "task_ids": waiting})],
        )
    if await session.scalar(unconfirmed_tasks(task)):
        return await lifecycle.finish(
            session, service, token, "failed", {"error": "复核未完成。"}
        )
    result = steps[release.target].get("output", {})
    return await lifecycle.finish(
        session,
        service,
        token,
        "succeeded",
        {
            "summary": summary(release, steps, result),
            "workflow_result": result,
        },
    )
