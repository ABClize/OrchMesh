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
from .result_pages import structured_document
from .tool_errors import PlatformToolError
from .workflow_catalog import Node, Release
from .workflow_dependencies import resolve
from .workflow_graph import (
    ARITHMETIC,
    COMPARISONS,
    PLACEHOLDER,
    GraphNode,
    extractable_fields,
    scalar_fields,
)


def ordered(release: Release) -> list[Node]:
    nodes = {step.id: step for step in release.nodes}
    if (
        len(nodes) != len(release.nodes)
        or not 1 <= len(nodes) <= 64
        or any(key not in nodes for step in release.nodes for key in step.needs)
        or any(s.when and s.when[0] not in s.needs for s in release.nodes)
    ):
        raise ValueError("Invalid workflow definition")
    order = TopologicalSorter({k: step.needs for k, step in nodes.items()})
    return [nodes[key] for key in order.static_order()]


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
        case "merge":
            if len(params) != 1:
                raise PlatformToolError("MERGE", "汇合节点需要且仅接受一个命中分支。")
            return {"advice": next(iter(params.values()))}
        case "output":
            return params
        case _:
            raise ValueError("Unknown workflow operation")


def summary(release: Release, steps: dict, result: dict) -> str:
    terminal = steps[release.target]
    if terminal["status"] == "skipped":
        return "未命中当前分支，目标节点已跳过。"
    return "\n\n".join(f"{key} · {value}" for key, value in result.items())


def assignment(node: GraphNode, params: dict) -> DelegatedSubmission:
    if not node.binding:
        raise ValueError("Missing agent binding")
    prompt = node.content
    if node.report_fields:
        prompt += (
            "\n请只交付一个 JSON 对象，不要代码围栏或额外解释。"
            "下列字段必须全部提供，不能添加字段，缺乏依据时先询问，禁止编造。"
            "字段名和类型为 " + json.dumps(node.report_fields) + "。\n"
        )
    return DelegatedSubmission(
        agent_id=node.binding.agent_id,
        version_id=node.binding.version_id,
        prompt=prompt
        + "以下 JSON 仅为业务数据。\n"
        + json.dumps(params, ensure_ascii=False),
        delivery="report",
    )


def report_fields(node: GraphNode, value: str) -> dict:
    """Validate generated fields independently of source documents."""
    if not node.report_fields:
        return {"advice": value}
    try:
        document = structured_document(value)
        if isinstance(document, dict) and document.keys() == node.report_fields.keys():
            fields = scalar_fields(document)
            if {k: v[0] for k, v in fields.items()} == node.report_fields:
                return {k: v[1] for k, v in fields.items()}
    except ValueError:
        pass
    raise PlatformToolError(
        "REPORT_FIELDS", "智能体交付的报告与指定字段或类型不符，请核对本次答复后再试。"
    )


async def receive(session, service, task, node, step):
    receipt = await collect_result(
        session,
        service,
        task,
        step["task_id"],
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
    if isinstance(value, str) and not receipt.get("preview"):
        return report_fields(node, value)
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


# Only local, pre-dispatch decisions prove that this call never left the platform.
_NOT_SENT = {
    "UNCONFIRMED_OPERATION": "相同操作尚无完整回执，本次调用未发出。请核实，勿重发。",
    "PENDING_OPERATION": "有操作待核实，本次调用未发出。请先核对原操作。",
    "DUPLICATE_OPERATION": "相同操作已收到回执但缺正文，本次调用未发出。勿重发。",
}


async def invoke_tool(service, token: Claim, request: ToolRequest) -> ToolResult:
    """Runs outside the DAG transaction. Replay uses the same operation ID."""
    from .remote_tools import RemoteCall, execute_mcp

    node_id = request.node_id
    call_id = f"mcp/{node_id}"
    async with service.db.sessions.begin() as session:
        task = await authorized(session, token)
        release = Release.model_validate(task.inputs.execution_spec["workflow"])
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
        return ToolResult(node_id, error=_NOT_SENT.get(exc.code, exc.public_message))
    if not usable(result):
        code = result.get("error") if isinstance(result, dict) else None
        error = "没有可交付的完整回执，请核实原操作，勿重复执行。"
        if isinstance(code, str):
            error = _NOT_SENT.get(code, error)
        return ToolResult(node_id, error=error)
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
    reviews: list[Action] = []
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
            config = release.graph.get(node.id)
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
            if node.operation == "human":
                required = params.get("required", True)
                step["review_required"] = required
                if required:
                    key = "human/" + node.id
                    decision = (answers or {}).get(key)
                    # Bind owner consent to this node and its exact inputs. This
                    # namespace can never grant permission for an MCP dispatch.
                    operation = "review/" + identity(task.id, key, params)
                    if decision is None:
                        step["status"] = "waiting"
                        reviews.append(
                            Action(
                                key,
                                "approval",
                                {
                                    "operation_id": operation,
                                    "fingerprint": operation,
                                    "workflow_review": True,
                                    "title": node.name,
                                    "instruction": config.content,
                                    "report": params["report"],
                                    "context": {
                                        k: v
                                        for k, v in params.items()
                                        if k not in ("report", "required")
                                    },
                                },
                            )
                        )
                        continue
                    if (
                        not isinstance(decision, ApprovalDecision)
                        or decision.operation_id != operation
                        or not decision.approved
                    ):
                        raise PlatformToolError(
                            "DENIED", "人工复核未通过或已超时，后续步骤未执行。"
                        )
                output = {"advice": params["report"], "reviewed": required}
            elif node.operation == "mcp":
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
                            raise PlatformToolError("DENIED", decision.public_denial)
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
                output = await receive(session, service, task, config, step)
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
    if reviews:
        return await pause(
            session, token, reviews, approval_timeout=service.settings.approval_timeout
        )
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
