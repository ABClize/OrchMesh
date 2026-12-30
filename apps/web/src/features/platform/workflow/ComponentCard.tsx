import { useLayoutEffect, type MouseEvent } from "react";
import {
  Handle,
  NodeToolbar,
  Position,
  useUpdateNodeInternals,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import {
  ArrowRightToLine,
  ChevronDown,
  ChevronUp,
  CircleAlert,
  CopyPlus,
  ListFilter,
  Play,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "../catalog";
import { ComponentIcon } from "./CanvasLibrary";
import { AgentCapabilities } from "./AgentCapabilities";
import { ToolFields } from "./ToolAccess";
import { AgentVersionSelect, stepLabel } from "./Inspector";
import { StepDuration } from "./StepDuration";

import {
  descriptions,
  contentPatch,
  inputPorts,
  outputPorts,
  typeNames,
  orderedFields,
} from "./nodes";
import { portColors, type Socket } from "./canvasGraph";
import type { GraphNode, Port } from "./types";

type Step = components["schemas"]["WorkflowStep"];
type CardData = {
  overview: boolean;
  node: GraphNode;
  agents: PublishedAgent[];
  update: (patch: Partial<GraphNode>) => void;
  edit: () => void;
  run: (scope: "only" | "until") => void;
  inspect: () => void;
  remove: () => void;
  clone: () => void;
  step?: Step;
  problem?: string;
  locked: boolean;
  multiple: boolean;
  activate: (pin: Socket) => void;
  active?: Socket;
  compatible: (pin: Socket) => boolean;
};
export type CardNode = Node<CardData, "component">;

function CommonInputs({ node, agents, locked, update }: CardData) {
  const op = node.operation;
  const hasAgent = op === "agent";
  const body = ["human", "agent", "text", "note"].includes(op);
  const math = op === "math" || op === "condition";
  if (op === "mcp" || op === "extract" || op === "subflow")
    return (
      <div className="omf-params nodrag nopan">
        <ToolFields node={node} edit={update} disabled={locked} compact />
      </div>
    );
  if (!body && !math && !hasAgent) return null;
  return (
    <div className="omf-params nodrag nopan">
      {hasAgent && (
        <label>
          智能体版本
          <AgentVersionSelect
            node={node}
            agents={agents}
            edit={update}
            label={node.name + "的智能体版本"}
            disabled={locked}
          />
        </label>
      )}
      {hasAgent && node.binding && (
        <AgentCapabilities binding={node.binding} compact />
      )}
      {body && (
        <textarea
          className="nowheel"
          aria-label={op === "note" ? "便签内容" : node.name + "的内容"}
          placeholder={
            op === "note"
              ? "写下说明…"
              : op === "human"
                ? "填写要核对的事项…"
                : op === "agent"
                  ? "输入委派要求…"
                  : op === "text"
                    ? "输入 {count} 自动添加字段…"
                    : "输入固定文本…"
          }
          rows={op === "note" ? 5 : 2}
          maxLength={4000}
          value={node.content ?? ""}
          disabled={locked}
          onChange={(ev) => update(contentPatch(node, ev.target.value))}
        />
      )}
      {math && (
        <div className="omf-equation">
          <NativeSelect
            aria-label={node.name + "的运算符"}
            size="sm"
            value={node.operator}
            disabled={locked}
            onChange={(ev) => update({ operator: ev.target.value })}
          >
            {(op === "math"
              ? ["+", "-", "*", "//", "%"]
              : [">", ">=", "==", "<", "<=", "!="]
            ).map((v) => (
              <option key={v} value={v}>
                {v}
              </option>
            ))}
          </NativeSelect>
          {op === "condition" && (
            <input
              type="number"
              min={-1e9}
              max={1e9}
              step={1}
              aria-label={node.name + "的阈值"}
              value={node.threshold ?? 0}
              disabled={locked}
              onChange={(ev) => update({ threshold: Number(ev.target.value) })}
            />
          )}
        </div>
      )}
    </div>
  );
}

function Pin({
  port,
  side,
  data,
}: {
  port: Port;
  side: "source" | "target";
  data: CardData;
}) {
  const { locked, node, active } = data;
  const pin = { nodeId: node.id, side, key: port.key };
  const chosen =
    !!active &&
    active.nodeId === node.id &&
    active.side === side &&
    active.key === port.key;
  const input = side === "target";
  const hint =
    port.type === "control"
      ? "只控制执行顺序，不传递字段"
      : port.key === "add"
        ? "连接字段将自动命名"
        : port.key + " · " + typeNames[port.type];
  return (
    <Handle
      id={port.key}
      type={side}
      position={input ? Position.Left : Position.Right}
      isConnectable={!locked}
      isConnectableStart={!locked}
      isConnectableEnd={!locked}
      role="button"
      aria-pressed={chosen}
      aria-disabled={locked}
      tabIndex={locked ? -1 : 0}
      data-match={active && !chosen ? data.compatible(pin) : undefined}
      onClick={(ev) => {
        ev.stopPropagation();
        if (!locked) data.activate(pin);
      }}
      onKeyDown={(ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.stopPropagation();
          ev.preventDefault();
          if (!locked) data.activate(pin);
        }
      }}
      className="omf-pin"
      title={hint}
      aria-label={node.name + (input ? "输入" : "输出") + port.label}
      style={{ backgroundColor: portColors[port.type] }}
    />
  );
}
function display(value: unknown) {
  return typeof value === "boolean" ? (value ? "是" : "否") : String(value);
}

function overviewText(node: GraphNode, inputs: Port[], outputs: Port[]) {
  switch (node.operation) {
    case "input":
      return (
        "收集 · " +
        outputs
          .filter((p) => p.type !== "control")
          .map((p) => p.label)
          .join("、")
      );
    case "output":
      return (
        "交付 · " +
        inputs
          .filter((p) => !!node.fields[p.key])
          .map((p) => p.label)
          .join("、")
      );
    case "agent":
      return (
        "交付 · " +
        (Object.keys(node.report_fields ?? {}).length
          ? outputs
              .filter((p) => p.type !== "control")
              .map((p) => p.label)
              .join("、")
          : "分析报告")
      );
    case "human":
      return node.fields.required
        ? "条件成立时由发起人复核，否则免复核"
        : "每次都由发起人复核";
    case "condition":
      return "按输入值判断是否满足条件";
  }
}

export function ComponentCard({ data, selected }: NodeProps<CardNode>) {
  const { node, update, step, locked, problem } = data;
  const inputs = inputPorts(node),
    outputs = outputPorts(node);
  const overview = data.overview && node.operation !== "note";
  const summary = overview
    ? overviewText(node, inputs, outputs)
    : descriptions[node.operation];
  const pins = JSON.stringify([
    overview,
    node.collapsed,
    inputs,
    outputs,
    step?.status,
  ]);
  const refresh = useUpdateNodeInternals();
  useLayoutEffect(() => refresh(node.id), [refresh, pins, node.id]);
  const select = (ev: MouseEvent) => ev.stopPropagation();
  const note = node.operation === "note";
  const canCopy = !["input", "output"].includes(node.operation);
  function rows(ports: Port[], side: "source" | "target") {
    const input = side === "target";
    if (!ports.length) return null;
    return (
      <div className={input ? "omf-in" : "omf-out"}>
        {ports.map((port) => {
          const { key, label } = port;
          const source =
            key === "when"
              ? node.when
              : key === "needs"
                ? node.needs?.join("、")
                : node.constants && Object.hasOwn(node.constants, key)
                  ? "固定 · " + String(node.constants[key])
                  : node.fields[key];
          const val = step?.output?.[key];
          const info =
            (input ? source : val != null ? display(val) : null) ?? "";
          return (
            <div className="omf-row" key={key} data-kind={port.type}>
              <Pin data={data} side={side} port={port} />
              {!node.collapsed && (
                <>
                  <span
                    title={key}
                    className={key === "add" ? "text-primary" : ""}
                  >
                    {key === "add" ? "+ " : ""}
                    {label}
                  </span>
                  <small title={info || typeNames[port.type]}>
                    {info || typeNames[port.type]}
                  </small>
                </>
              )}
            </div>
          );
        })}
      </div>
    );
  }
  return (
    <div
      className="omf-card"
      data-note={note}
      data-collapsed={!!node.collapsed}
      data-selected={selected}
    >
      <NodeToolbar
        isVisible={selected && !data.multiple}
        position={Position.Top}
        offset={9}
      >
        <div className="omf-actions nodrag nopan" onClick={select}>
          <Button variant="ghost" size="sm" onClick={data.edit}>
            <SlidersHorizontal />
            配置
          </Button>
          {!note && (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => data.run("until")}
              title="重新执行这一步和它依赖的步骤"
            >
              <ArrowRightToLine />
              从头跑到这一步
            </Button>
          )}
          {!locked && canCopy && (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={data.clone}
              aria-label="创建组件副本"
              title="创建副本"
            >
              <CopyPlus />
            </Button>
          )}
          {!locked && (
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={data.remove}
              aria-label="删除组件"
              title="删除"
            >
              <Trash2 />
            </Button>
          )}
        </div>
      </NodeToolbar>
      <div className="omf-heading">
        <ComponentIcon operation={node.operation} />
        <strong title={node.name}>{node.name}</strong>
        {problem && (
          <button
            className="nodrag text-warning"
            title={problem}
            aria-label={problem}
            onClick={data.edit}
          >
            <CircleAlert size={16} />
          </button>
        )}
        <div className="nodrag inline-flex" onClick={select}>
          {!note && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={"只试这一步 · " + node.name}
              title="只试这一步"
              onClick={() => data.run("only")}
            >
              <Play />
            </Button>
          )}
          {!locked && (
            <Button
              variant="ghost"
              size="icon-xs"
              aria-label={(node.collapsed ? "展开" : "折叠") + node.name}
              onClick={() => update({ collapsed: !node.collapsed })}
            >
              {node.collapsed ? <ChevronDown /> : <ChevronUp />}
            </Button>
          )}
        </div>
      </div>
      {!node.collapsed && !note && (
        <p className="line-clamp-2 [overflow-wrap:anywhere]" title={summary}>
          {summary}
        </p>
      )}
      {!node.collapsed && <CommonInputs {...data} />}
      {overview ? (
        <>
          {inputs.length > 0 && (
            <Handle
              type="target"
              position={Position.Left}
              isConnectable={false}
            />
          )}
          {outputs.length > 0 && (
            <Handle
              type="source"
              position={Position.Right}
              isConnectable={false}
            />
          )}
        </>
      ) : (
        <div className="omf-ports">
          {rows(inputs, "target")}
          {rows(outputs, "source")}
        </div>
      )}
      {step && (
        <button
          className="omf-result nodrag"
          data-status={step.status}
          title={step.error || "查看试运行结果"}
          onClick={(ev) => {
            select(ev);
            data.inspect();
          }}
        >
          <ListFilter size={14} />
          {stepLabel(step)}
          <StepDuration step={step} />
          <span>
            {step.error ??
              orderedFields(step.output ?? {})
                .map((key) => display(step.output?.[key]))
                .join(" · ")}
          </span>
        </button>
      )}
    </div>
  );
}
