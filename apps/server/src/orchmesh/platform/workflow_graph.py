"""Validate an authored flow before admitting it into the existing task runtime."""

import json
import operator
import re
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    StrictBool,
    StrictStr,
    create_model,
    model_validator,
)

from .result_pages import structured_document

if TYPE_CHECKING:
    from .workflow_catalog import Release

_LIMIT = 1_000_000_000
_RESERVED = {
    "constructor",
    "prototype",
    "toString",
    "toLocaleString",
    "valueOf",
    "hasOwnProperty",
    "isPrototypeOf",
    "propertyIsEnumerable",
}
RESERVED_FIELDS = _RESERVED | {"when", "needs", "done", "add"}
Operation = Literal[
    "input",
    "pack",
    "condition",
    "stock",
    "packaging",
    "full",
    "merge",
    "output",
    "agent",
    "subflow",
    "mcp",
    "extract",
    "text",
    "math",
    "note",
]
Scope = Literal["whole", "only", "until"]
FieldName = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,39}$")]
InputKind = Literal["integer", "quantity", "text"]
Integer = Annotated[int, Field(ge=-_LIMIT, le=_LIMIT, strict=True)]
Quantity = Annotated[int, Field(gt=0, le=_LIMIT, strict=True)]
Text = Annotated[str, Field(max_length=4000, pattern=r"\S")]
Coordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000, strict=True)]
Reference = Annotated[str, Field(max_length=81)]


class Binding(BaseModel, extra="forbid", frozen=True):
    agent_id: str = Field(min_length=1, max_length=64)
    version_id: str = Field(min_length=1, max_length=64)


ToolKind = Literal["integer", "text", "boolean"]


def extractable_fields(source: str) -> dict[str, tuple[ToolKind, str | int | bool]]:
    """Offer exactly the scalar keys the extraction step could read."""
    try:
        data = structured_document(source)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    fields: dict[str, tuple[ToolKind, str | int | bool]] = {}
    for key, value in data.items():
        if not key.strip() or len(key) > 128 or "\x00" in key:
            continue
        if type(value) is bool:
            fields[key] = ("boolean", value)
        elif type(value) is int and abs(value) <= _LIMIT:
            fields[key] = ("integer", value)
        elif isinstance(value, str) and "\x00" not in value:
            fields[key] = ("text", value)
    return fields


class WorkflowTool(BaseModel, extra="forbid", frozen=True):
    key: str = Field(pattern=r"^[a-f0-9]{64}$")
    connection: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=256)
    parameters: dict[FieldName, ToolKind] = Field(max_length=32)
    required: list[FieldName] = Field(max_length=32)


class Subflow(BaseModel, extra="forbid", frozen=True):
    workflow_id: str = Field(min_length=1, max_length=64)
    version_id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=100)
    inputs: dict[FieldName, InputKind] = Field(max_length=32)
    outputs: dict[FieldName, Literal["integer", "text", "quantity", "boolean"]] = Field(
        max_length=33
    )


class GraphNode(BaseModel, extra="forbid", frozen=True):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    name: str = Field(max_length=100)
    operation: Operation
    x: Coordinate = 0
    y: Coordinate = 0
    fields: dict[FieldName, Reference] = Field(default_factory=dict, max_length=32)
    binding: Binding | None = None
    tool: WorkflowTool | None = None
    subflow: Subflow | None = Field(default=None, exclude_if=lambda v: v is None)
    constants: dict[FieldName, StrictStr | Integer | StrictBool] = Field(
        default_factory=dict, max_length=32
    )
    result_kind: ToolKind = "text"
    content: str = Field(default="", max_length=4000)
    threshold: Integer = 0
    operator: str = Field(default=">", max_length=2)
    inputs: dict[FieldName, InputKind] = Field(default_factory=dict, max_length=32)
    when: Reference | None = None
    needs: list[Reference] = Field(default_factory=list, max_length=64)
    collapsed: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def safe_keys(self):
        if self.id in _RESERVED or RESERVED_FIELDS.intersection(
            (*self.fields, *self.inputs, *self.constants)
        ):
            raise ValueError("节点或字段名与系统保留字冲突")
        return self


class WorkflowGraph(BaseModel, extra="forbid", frozen=True):
    name: str = Field(max_length=100)
    description: str = Field(default="", max_length=1000)
    nodes: list[GraphNode] = Field(max_length=64)

    @model_validator(mode="after")
    def bounded(self):
        if len({n.id for n in self.nodes}) != len(self.nodes):
            raise ValueError("节点编号重复")
        payload = self.model_dump_json().encode()
        if b"\\u0000" in payload or len(payload) > 256 * 1024:
            raise ValueError("工作流包含空字符或超过 256 KiB")
        return self

    def get(self, key: str) -> GraphNode:
        for node in self.nodes:
            if node.id == key:
                return node
        raise ValueError(f"节点 {key} 不存在")


class _Inputs(BaseModel, extra="forbid", strict=True, serialize_by_alias=True):
    @model_validator(mode="after")
    def bounded(self):
        values = self.model_dump()
        if any(isinstance(v, str) and "\x00" in v for v in values.values()):
            raise ValueError("输入内容不能包含空字符")
        if len(json.dumps(values, ensure_ascii=False)) > 16_000:
            raise ValueError("输入内容过长")
        return self


def input_schema(
    graph: WorkflowGraph, scope: Scope, target: str, included: set[str]
) -> type[BaseModel]:
    node = graph.get(target)
    if scope == "only" and node.operation != "input":
        kinds = _required(node) or _dynamic_keys(graph, node)
    else:
        kinds = next(
            (
                n.inputs
                for n in graph.nodes
                if n.operation == "input" and n.id in included
            ),
            {},
        )
    types = {"quantity": Quantity, "integer": Integer, "text": Text, "boolean": bool}
    declarations = {}
    for i, (key, kind) in enumerate(kinds.items()):
        default = None if scope == "only" and node.operation == "merge" else ...
        declarations[f"arg_{i}"] = (
            types[kind],
            Field(default=default, alias=key, exclude_if=lambda value: value is None),
        )
    return create_model(
        "WorkflowInputs",
        __base__=_Inputs,
        **declarations,
    )


def compile_graph(
    graph: WorkflowGraph,
    workflow_id: str,
    version_id: str,
    *,
    scope: Scope = "whole",
    target: str | None = None,
) -> "Release":
    from .workflow_catalog import Node, Release

    nodes = {n.id: n for n in graph.nodes if n.operation != "note"}
    if not graph.name.strip():
        raise ValueError("请填写工作流名称")
    if scope == "whole":
        outputs = [n.id for n in nodes.values() if n.operation == "output"]
        if len(outputs) != 1:
            raise ValueError("工作流需要一个交付结果节点")
        target = outputs[0]
    if not target or target not in nodes or scope not in ("whole", "until", "only"):
        raise ValueError("请选择可执行的目标节点")
    plan: dict[str, Node] = {}

    def visit(key: str):
        if key in plan:
            return
        source = nodes.get(key)
        if not source:
            raise ValueError(f"上游节点 {key} 不存在")
        try:
            deps, when = _dependencies(graph, source, scope == "only")
        except ValueError as exc:
            raise ValueError(f"「{source.name}」{exc}") from exc
        plan[key] = Node(
            id=key,
            name=source.name,
            operation=source.operation,
            binding=source.binding,
            needs=deps,
            when=when,
        )
        for dep in deps:
            visit(dep)

    visit(target)
    if scope == "whole":
        if sum(n.operation == "input" for n in nodes.values()) != 1:
            raise ValueError("工作流需要一个输入节点")
        for n in nodes.values():
            if n.id not in plan:
                raise ValueError(f"「{n.name}」未连接到交付结果")
    if sum(n.operation == "input" for n in plan.values()) > 1:
        raise ValueError("试跑范围存在多个输入节点")
    try:
        order = TopologicalSorter({k: s.needs for k, s in plan.items()}).static_order()
        sequence = tuple(plan[k] for k in order)
    except CycleError:
        raise ValueError("工作流连线存在循环") from None
    return Release(
        workflow_id=workflow_id,
        version_id=version_id,
        name=graph.name,
        description=graph.description,
        nodes=sequence,
        graph=graph,
        scope=scope,
        target=target,
    )


_PACK_KEYS = ("boxes", "last_box_cups", "empty_slots")


def _required(node: GraphNode) -> dict[str, str] | None:
    order = {"cups": "quantity", "capacity": "quantity"}
    match node.operation:
        case "extract":
            return {"source": "text"}
        case "subflow" if node.subflow:
            return dict(node.subflow.inputs)
        case "mcp" if node.tool:
            return {
                k: v
                for k, v in node.tool.parameters.items()
                if k not in node.constants
                and (k in node.tool.required or k in node.fields)
            }
        case "input" | "full":
            return {}
        case "pack":
            return order
        case "stock":
            return {"warehouse": "text"}
        case "condition":
            return {"value": "integer"}
        case "packaging":
            return {**order, **dict.fromkeys(_PACK_KEYS, "integer")}
        case "merge":
            return {"yes": "text", "no": "text"}
        case "math":
            return {"a": "integer", "b": "integer"}
        case _:
            return None


def _source(graph: WorkflowGraph, ref: str) -> tuple[GraphNode, str, str]:
    key, _, port = ref.partition(".")
    sender = graph.get(key)
    ports: dict[str, str]
    match sender.operation:
        case "input":
            ports = dict(sender.inputs)
        case "pack":
            ports = dict.fromkeys(_PACK_KEYS, "integer")
        case "stock":
            ports = {"available_boxes": "integer"}
        case "condition":
            ports = {"partial": "boolean"}
        case "extract":
            ports = {"result": sender.result_kind}
        case "subflow":
            ports = dict(sender.subflow.outputs) if sender.subflow else {}
        case "math" | "mcp":
            ports = {"result": "text" if sender.operation == "mcp" else "integer"}
        case "output" | "note":
            ports = {}
        case _:
            ports = {"advice": "text"}
    if port not in ports:
        raise ValueError(f"字段来源 {ref} 已失效")
    return sender, port, ports[port]


def output_types(graph: WorkflowGraph, target: str) -> dict:
    fields = {k: _source(graph, ref)[2] for k, ref in graph.get(target).fields.items()}
    if {*_PACK_KEYS, "available_boxes"} <= fields.keys():
        fields["sufficient"] = "boolean"
    return fields


def _dynamic_keys(graph: WorkflowGraph, node: GraphNode) -> dict[str, str]:
    result = {}
    for key, ref in node.fields.items():
        try:
            result[key] = _source(graph, ref)[2]
        except ValueError:
            result[key] = "text"
    return result


COMPARISONS = {
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
    "==": operator.eq,
    "!=": operator.ne,
}
ARITHMETIC = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "//": operator.floordiv,
    "%": operator.mod,
}
PLACEHOLDER = re.compile(r"\{([a-zA-Z][a-zA-Z0-9_]*)\}")


def _validate_config(node: GraphNode, only: bool):
    op = node.operation
    if not node.name.strip():
        raise ValueError(f"请填写节点 {node.id} 的名称")
    if op == "extract" and (not node.content.strip() or len(node.content) > 128):
        raise ValueError("请填写 JSON 字段名，最多 128 字")
    if (op == "subflow") != (node.subflow is not None):
        raise ValueError("请选择已发布的子流程，仅子流程节点可以绑定流程")
    if op == "mcp" and not node.tool:
        raise ValueError("请选择已检测的 MCP 工具")
    if node.constants:
        if op != "mcp" or not node.tool:
            raise ValueError("只有 MCP 工具可设置固定值")
        for field, value in node.constants.items():
            kind = node.tool.parameters.get(field)
            if field in node.fields or not kind:
                raise ValueError(f"固定值 {field} 与工具或连线冲突")
            if type(value) is not {"integer": int, "text": str, "boolean": bool}[kind]:
                raise ValueError(f"固定值 {field} 类型不符合工具要求")
            if isinstance(value, str) and (not value.strip() or len(value) > 4000):
                raise ValueError(f"固定值 {field} 需填写 1 到 4000 个字符")
    if op != "mcp" and node.tool:
        raise ValueError("此节点不接受工具绑定")
    if op in ("stock", "packaging", "agent"):
        if not node.binding:
            raise ValueError("请选择已发布的智能体版本")
    elif node.binding:
        raise ValueError("此节点不接受智能体绑定")
    if op == "input":
        if not node.inputs or node.needs:
            raise ValueError("输入节点需声明字段，不能有前置节点")
    elif node.inputs:
        raise ValueError("只有输入节点可以声明流程输入")
    if op == "condition" and node.operator not in COMPARISONS:
        raise ValueError("不支持此比较运算")
    if op == "math" and node.operator not in ARITHMETIC:
        raise ValueError("不支持此整数运算")
    if op in ("full", "agent", "text") and not node.content.strip():
        raise ValueError("请填写文本或委派说明")
    if op == "text":
        if re.search(r"\{[a-zA-Z]", PLACEHOLDER.sub("", node.content)):
            raise ValueError("模板引用格式错误，请使用 {字段名}")
        for key in PLACEHOLDER.findall(node.content):
            if key not in node.fields:
                raise ValueError(f"模板中的 {key} 未连接")
    if op == "output" and not node.fields:
        raise ValueError("请至少选择一个交付字段")
    required = _required(node)
    if required is not None:
        if not only and (missing := required.keys() - node.fields.keys()):
            raise ValueError(f"请连接字段 {', '.join(sorted(missing))}")
        if node.fields.keys() - required.keys():
            raise ValueError("存在无效的输入字段")


def _pack_sources(graph: WorkflowGraph, node: GraphNode):
    if not set(_PACK_KEYS) <= node.fields.keys():
        return
    pack = graph.get(node.fields["boxes"].partition(".")[0])
    if (
        pack.operation != "pack"
        and not (node.operation == "output" and pack.operation == "subflow")
    ) or any(node.fields[key] != f"{pack.id}.{key}" for key in _PACK_KEYS):
        raise ValueError("箱数、尾箱杯数和空位须分别来自同一个装箱节点的对应字段")
    if node.operation == "packaging":
        if any(node.fields[k] != pack.fields.get(k) for k in ("cups", "capacity")):
            raise ValueError("杯数和容量须与装箱计算的来源相同")
    elif "available_boxes" in node.fields:
        source, port, _ = _source(graph, node.fields["available_boxes"])
        direct = (
            source.operation == "extract"
            and port == "result"
            and source.result_kind == "integer"
            and source.content == "available_boxes"
            and graph.get(source.fields.get("source", "").partition(".")[0]).operation
            == "mcp"
        )
        if (
            not direct
            and not (
                source.id == pack.id
                and source.operation == "subflow"
                and port == "available_boxes"
            )
            and (source.operation != "stock" or port != "available_boxes")
        ):
            raise ValueError(
                "可用箱数必须取自核对库存节点或 MCP 回执的 available_boxes 整数字段"
            )
        if "sufficient" in node.fields:
            raise ValueError("库存是否充足由系统比较，不能另行指定")


def _dependencies(
    graph: WorkflowGraph, node: GraphNode, only: bool
) -> tuple[tuple[str, ...], tuple[str, bool] | None]:
    _validate_config(node, only)
    if only:
        return (), None
    deps = set(node.needs)
    for key in deps:
        upstream = graph.get(key)
        if upstream.when or upstream.operation in ("output", "note"):
            raise ValueError("条件分支须先汇合，备注和交付结果不能作为前置节点")
    when = None
    if node.when is not None:
        gate, _, side = node.when.partition(".")
        condition = graph.get(gate)
        if (
            node.operation
            not in ("full", "packaging", "text", "agent", "mcp", "subflow")
            or side not in ("yes", "no")
            or condition.operation != "condition"
        ):
            raise ValueError("分支必须连接到条件节点的是或否出口")
        if node.operation == "full" and node.content.strip().startswith("全部装满"):
            if condition.operator not in COMPARISONS:
                raise ValueError("条件节点使用了不支持的比较运算")
            ref = condition.fields.get("value", "")
            if (
                side != "no"
                or condition.operator != ">"
                or condition.threshold != 0
                or not ref.endswith(".empty_slots")
                or _source(graph, ref)[0].operation != "pack"
            ):
                raise ValueError("当前分支不一定满箱，请修改整箱说明")
        when = (gate, side == "yes")
        deps.add(gate)
    required = _required(node) or {}
    branch_gate = None
    for field, ref in node.fields.items():
        sender, _, kind = _source(graph, ref)
        expected = required.get(field)
        if (
            expected
            and expected != kind
            and {expected, kind} != {"quantity", "integer"}
        ):
            raise ValueError(f"字段 {field} 与 {ref} 的类型不一致")
        if node.operation == "merge":
            gateway, _, route = (sender.when or "").partition(".")
            if not gateway or route != field or branch_gate not in (None, gateway):
                raise ValueError("请按是、否方向汇合同一条件下的两条分支")
            branch_gate = gateway
        elif sender.when:
            raise ValueError("条件分支必须先汇合再传给下游")
        deps.add(sender.id)
    if node.operation in ("packaging", "output"):
        _pack_sources(graph, node)
    return tuple(sorted(deps)), when
