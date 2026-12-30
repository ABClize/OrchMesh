import { reviewLabel } from "@/features/observation/model";
import { useMemo, useState } from "react";
import {
  Check,
  Pencil,
  Plus,
  Trash2,
  AlertCircle,
  ArrowRight,
  Link2,
  Play,
  X,
} from "lucide-react";
import { AgentCapabilities } from "./AgentCapabilities";
import { McpAccess } from "../McpAccess";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ToolFields, McpParameter } from "./ToolAccess";
import { NativeSelect } from "@/components/ui/native-select";
import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "../catalog";
import { ComponentIcon } from "./CanvasLibrary";
import {
  conditional,
  contentPatch,
  connect,
  connectionError,
  descriptions,
  disconnect,
  dynamic,
  editField,
  inputPorts,
  issues,
  outputPorts,
  orderedEntries,
  sourceOptions,
  titles,
  typeNames,
  validKey,
} from "./nodes";
import type { WorkflowGraph, GraphNode, Port } from "./types";
import { FreezeButton } from "./FrozenSamples";
import { StepDuration } from "./StepDuration";
import "./inspector.css";

type Editor = {
  graph: WorkflowGraph;
  node: GraphNode;
  onChange: (graph: WorkflowGraph) => void;
};
type Props = Editor & {
  onRun: (scope: "only" | "until", target: string) => void;
  onClose: () => void;
  agents: PublishedAgent[];
  step?: components["schemas"]["WorkflowStep"];
  sampleFrom?: string;
  locked: boolean;
};

export function Source({
  editor,
  p,
  disabled,
  label,
  optionsFor,
}: {
  editor: Editor;
  p: Port;
  disabled?: boolean;
  label?: string;
  optionsFor?: ReturnType<typeof sourceOptions>;
}) {
  const { graph, node, onChange } = editor;
  const value = (p.key === "when" ? node.when : node.fields[p.key]) ?? "";
  const options = (optionsFor ?? sourceOptions(graph))(node, p.key);
  const stale = !!value && !options.some((o) => o.ref === value);
  return (
    <NativeSelect
      aria-label={label ?? p.label + "来源"}
      disabled={disabled}
      className="w-full"
      size="sm"
      value={value}
      aria-invalid={stale}
      onChange={(e) => {
        const [source, key] = (e.target.value || value).split(".");
        const update = e.target.value ? connect : disconnect;
        onChange(update(graph, source, key, node.id, p.key));
      }}
    >
      <option value="">
        {node.operation === "human" && p.key === "required"
          ? "每次都复核"
          : p.key === "when"
            ? "始终执行"
            : value
              ? "断开连线"
              : "选择数据来源"}
      </option>
      {stale && (
        <option disabled value={value}>
          已失效 · {value}
        </option>
      )}
      {options.map((o) => (
        <option value={o.ref} key={o.ref}>
          {o.label}
        </option>
      ))}
    </NativeSelect>
  );
}

export function Inspector(props: Props) {
  const { node, onClose, onRun, locked, graph, onChange } = props;
  const op = node.operation;
  const problems = issues(graph).filter((i) => i.id === node.id);
  const edit = (patch: Partial<GraphNode>) =>
    onChange({
      ...graph,
      nodes: graph.nodes.map((n) =>
        n.id === node.id ? { ...n, ...patch } : n,
      ),
    });
  return (
    <aside className="omfi" aria-label="节点检查器">
      <header>
        <ComponentIcon operation={op} />
        <h2>{titles[op]}</h2>
        <Button
          variant="ghost"
          size="icon-xs"
          title="关闭检查器"
          aria-label="关闭检查器"
          onClick={onClose}
        >
          <X />
        </Button>
      </header>
      <div
        key={node.id}
        className="omfi-scroll"
        role="region"
        aria-label="节点配置"
        tabIndex={0}
      >
        {props.step && props.step.id === node.id && (
          <Evidence step={props.step} />
        )}
        <fieldset disabled={locked}>
          <section>
            <p>{descriptions[op]}</p>
            <label>
              节点名称
              <Input
                value={node.name}
                maxLength={100}
                onChange={(e) => edit({ name: e.target.value })}
              />
            </label>
            {problems.map(({ message }, i) => (
              <p className="omfi-error" key={i}>
                <AlertCircle size={14} />
                {message}
              </p>
            ))}
          </section>
          {op === "agent" && (
            <Binding node={node} agents={props.agents} edit={edit} />
          )}
          {(op === "mcp" || op === "extract" || op === "subflow") && (
            <section>
              <ToolFields node={node} edit={edit} disabled={locked} />
              {props.sampleFrom && (
                <p>
                  样例来自 {props.sampleFrom}
                  。点「只试这一步」可用上次返回的数据，完整试跑会重新查询。
                </p>
              )}
            </section>
          )}
          <Settings editor={props} edit={edit} />
          {op === "agent" && (
            <ReportFields node={node} key={node.id} edit={edit} />
          )}
          <Ports editor={props} edit={edit} />
          {op !== "input" && op !== "note" && <Scheduling editor={props} />}
        </fieldset>
      </div>
      {op !== "note" && (
        <footer>
          <Button
            size="sm"
            variant="outline"
            onClick={() => onRun("only", node.id)}
          >
            只试这一步
          </Button>
          <Button size="sm" onClick={() => onRun("until", node.id)}>
            <Play />
            从头跑到这一步
          </Button>
        </footer>
      )}
    </aside>
  );
}

type Edit = (patch: Partial<GraphNode>) => void;
type AgentProps = {
  node: GraphNode;
  agents: PublishedAgent[];
  edit: Edit;
  label?: string;
  disabled?: boolean;
};
export function AgentVersionSelect({
  node,
  agents,
  edit,
  label,
  disabled,
}: AgentProps) {
  const choices = agents;
  const current = agents.find((a) => a.id === node.binding?.agent_id);
  const version = node.binding?.version_id;
  const pinned =
    version && !choices.some((a) => a.published_version === version);
  return (
    <NativeSelect
      className="w-full"
      size="sm"
      disabled={disabled}
      aria-label={label ?? "已发布的智能体"}
      value={version ?? ""}
      onChange={(e) => {
        const agent = choices.find(
          (a) => a.published_version === e.target.value,
        );
        edit({
          binding: agent
            ? { agent_id: agent.id, version_id: agent.published_version }
            : null,
        });
      }}
    >
      <option value="">选择智能体及版本</option>
      {pinned && (
        <option disabled value={version}>
          {current?.name ?? "原智能体"} · {version.slice(0, 8)}（已固定）
        </option>
      )}
      {choices.map((a) => (
        <option key={a.id} value={a.published_version}>
          {a.name} · {a.published_version.slice(0, 8)}
        </option>
      ))}
    </NativeSelect>
  );
}
function Binding({ node, agents, edit }: AgentProps) {
  const choices = agents;
  const current = agents.find((a) => a.id === node.binding?.agent_id);
  const version = node.binding?.version_id;
  const pinned =
    version && !choices.some((a) => a.published_version === version);
  return (
    <section>
      <label>
        已发布的智能体
        <AgentVersionSelect node={node} agents={agents} edit={edit} />
      </label>
      {!choices.length && <p>请先发布可用的智能体。</p>}
      {pinned ? (
        <p>
          {current
            ? "保留已绑定版本。需要升级时请主动选择新版本，再次试跑并发布。"
            : "当前列表找不到该智能体，请确认版本和授权。"}
        </p>
      ) : (
        current && <p>{current.description}</p>
      )}
      {node.binding && (
        <AgentCapabilities key={version} binding={node.binding} />
      )}
      {current?.requires_mcp && version && (
        <McpAccess agent={{ ...current, published_version: version }} pinned />
      )}
    </section>
  );
}
function ReportFields({ node, edit }: { node: GraphNode; edit: Edit }) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<"text" | "integer" | "boolean">("text");
  const fields = node.report_fields ?? {};
  const keys = Object.keys(fields);
  const invalid = !!name && (!validKey(name) || Object.hasOwn(fields, name));
  return (
    <details
      className="rounded-lg border p-3"
      open={keys.length > 0 || undefined}
    >
      <summary className="cursor-pointer text-sm font-medium">
        交付格式 · {keys.length ? keys.length + " 个字段" : "文字报告"}
      </summary>
      <p className="mt-2 text-xs text-muted-foreground">
        默认交付一份文字报告。需要按结果分支时，可改用指定字段。更改后请核对下游连线。字段校验只检查格式。
      </p>
      {keys.map((key) => (
        <div key={key} className="omfi-row mt-2">
          <code>{key}</code>
          <span>{typeNames[fields[key]]}</span>
          <Button
            size="icon-xs"
            variant="ghost"
            aria-label={"移除交付字段 " + key}
            onClick={() => {
              const next = { ...fields };
              delete next[key];
              edit({ report_fields: next });
            }}
          >
            <Trash2 />
          </Button>
        </div>
      ))}
      <div className="omfi-row mt-2">
        <Input
          aria-label="交付字段名"
          value={name}
          placeholder="如 gap"
          maxLength={40}
          onChange={(e) => setName(e.target.value.trim())}
        />
        <NativeSelect
          aria-label="交付字段类型"
          size="sm"
          value={kind}
          onChange={(e) => setKind(e.target.value as typeof kind)}
        >
          <option value="text">文本</option>
          <option value="integer">整数</option>
          <option value="boolean">是或否</option>
        </NativeSelect>
        <Button
          aria-label="添加交付字段"
          size="icon-xs"
          disabled={!name || invalid || keys.length >= 32}
          onClick={() => {
            edit({ report_fields: { ...fields, [name]: kind } });
            setName("");
          }}
        >
          <Plus />
        </Button>
      </div>
      {invalid && (
        <p className="omfi-error">
          字段名不可重复，请用字母开头的英文、数字或下划线。
        </p>
      )}
    </details>
  );
}
function FieldName({
  editor,
  field,
  close,
}: {
  editor: Editor;
  field: string;
  close: () => void;
}) {
  const { node, graph, onChange } = editor;
  const [value, set] = useState(field);
  const current =
    node.operation === "input" ? (node.inputs ?? {}) : node.fields;
  const message = !value
    ? ""
    : !validKey(value) ||
        (node.operation === "human" && ["required", "report"].includes(value))
      ? "请用字母开头的英文、数字和下划线，避开保留字。"
      : value !== field && Object.hasOwn(current, value)
        ? "字段名重复。"
        : "";
  return (
    <form
      className="omfi-key"
      onSubmit={(e) => {
        e.preventDefault();
        if (!value || message) return;
        onChange(editField(graph, node, field, value));
        close();
      }}
    >
      <div className="omfi-row">
        <Input
          maxLength={40}
          autoFocus
          aria-label="新字段名"
          placeholder="字段名，如 count"
          value={value}
          aria-invalid={!!message}
          onChange={(e) => set(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              e.stopPropagation();
              close();
            }
          }}
        />
        <Button
          type="submit"
          size="icon-xs"
          disabled={!value || !!message}
          aria-label="确认"
          title="确认"
        >
          <Check />
        </Button>
        <Button
          type="button"
          size="icon-xs"
          variant="ghost"
          aria-label="取消"
          title="取消"
          onClick={close}
        >
          <X />
        </Button>
      </div>
      {message && <p className="omfi-error">{message}</p>}
    </form>
  );
}
function Ports({ editor, edit }: { editor: Editor; edit: Edit }) {
  const { node, graph, onChange } = editor;
  const options = useMemo(() => sourceOptions(graph), [graph]);
  const [editing, set] = useState<string | null>(null);
  const input = node.operation === "input";
  const review = node.operation === "human";
  const editable = dynamic(node) || input || review;
  const sources = input
    ? outputPorts(node).filter((p) => p.key !== "done")
    : inputPorts(node).filter((p) => !["needs", "when", "add"].includes(p.key));
  const results = input
    ? []
    : outputPorts(node).filter((p) => p.key !== "done");
  const close = () => set(null);
  return (
    <>
      {(!!sources.length || editable) && (
        <section>
          <div className="omfi-row">
            <h3>
              <Link2 size={14} />
              {input ? "必填输入" : "字段来源"}
            </h3>
            {editable && (
              <Button
                variant="ghost"
                size="xs"
                className="ml-auto text-primary"
                onClick={() => set("")}
                disabled={sources.length >= 32}
              >
                <Plus />
                添加字段
              </Button>
            )}
          </div>
          {editing === "" && (
            <FieldName editor={editor} field="" close={close} />
          )}
          {!sources.length && editing === null && (
            <p>
              {input
                ? "添加主助手需要收集的参数。"
                : "添加参数并选择来源，或拖动上游字段连到组件的“添加字段”端口。"}
            </p>
          )}
          {sources.map((p) => (
            <div className="omfi-field" key={p.key}>
              {editing === p.key ? (
                <FieldName editor={editor} field={p.key} close={close} />
              ) : (
                <div className="omfi-row">
                  <strong>{p.label}</strong>
                  {p.label !== p.key && <code>{p.key}</code>}
                  {editable &&
                  !(review && ["required", "report"].includes(p.key)) ? (
                    <div className="ml-auto flex">
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        aria-label={"重命名 " + p.key}
                        title="重命名字段"
                        onClick={() => set(p.key)}
                      >
                        <Pencil />
                      </Button>
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        aria-label={"移除 " + p.key}
                        title="移除字段"
                        onClick={() =>
                          onChange(editField(graph, node, p.key, ""))
                        }
                      >
                        <Trash2 />
                      </Button>
                    </div>
                  ) : (
                    <small>{typeNames[p.type]}</small>
                  )}
                </div>
              )}
              {input ? (
                <NativeSelect
                  className="w-full"
                  size="sm"
                  aria-label={p.label + "类型"}
                  value={p.type}
                  onChange={(e) => {
                    const type = e.target.value;
                    if (
                      type === "text" ||
                      type === "quantity" ||
                      type === "integer"
                    )
                      edit({ inputs: { ...node.inputs, [p.key]: type } });
                  }}
                >
                  <option value="text">文本 · 最多 4000 字</option>
                  <option value="quantity">正整数 · 1 至 10 亿</option>
                  <option value="integer">整数 · −10 亿至 10 亿</option>
                </NativeSelect>
              ) : (
                <McpParameter node={node} edit={edit} port={p}>
                  <Source editor={editor} p={p} optionsFor={options} />
                </McpParameter>
              )}
            </div>
          ))}
        </section>
      )}
      {!!results.length && (
        <section>
          <h3>输出</h3>
          {results.map((p) => (
            <div className="omfi-row" key={p.key}>
              <strong>{p.label}</strong>
              <code>{p.key}</code>
              <small>{typeNames[p.type]}</small>
            </div>
          ))}
        </section>
      )}
    </>
  );
}

const contentLabels = {
  agent: "委派说明",
  human: "复核说明",
  text: "模板内容",
  note: "便签说明",
};
const mathOperators = {
  "+": "加",
  "-": "减",
  "*": "乘",
  "//": "整除",
  "%": "取余",
};
const comparisons = {
  ">": "大于",
  ">=": "大于等于",
  "==": "等于",
  "<": "小于",
  "<=": "小于等于",
  "!=": "不等于",
};

function Settings({ editor, edit }: { editor: Editor; edit: Edit }) {
  const { node, graph } = editor;
  const op = node.operation;
  if (op === "human" || op === "agent" || op === "text" || op === "note") {
    return (
      <section>
        <label>
          {contentLabels[op]}
          <Textarea
            maxLength={4000}
            rows={4}
            value={node.content ?? ""}
            placeholder={
              op === "text"
                ? "例如，共 {count} 条记录"
                : op === "agent"
                  ? "写明任务目标和交付要求"
                  : ""
            }
            onChange={(e) => edit(contentPatch(node, e.target.value))}
          />
        </label>
        {op === "text" && (
          <p>
            输入 {"{count}"}{" "}
            自动添加字段。删除占位符时保留手动字段和已接好的连线。
          </p>
        )}
        {op === "text" && !!Object.keys(node.fields).length && (
          <div className="flex flex-wrap gap-1">
            {Object.keys(node.fields).map((key) => (
              <Button
                key={key}
                size="xs"
                variant="outline"
                onClick={() =>
                  edit(
                    contentPatch(node, (node.content ?? "") + "{" + key + "}"),
                  )
                }
                disabled={(node.content?.length ?? 0) + key.length + 2 > 4000}
              >
                {"{" + key + "}"}
              </Button>
            ))}
          </div>
        )}
      </section>
    );
  }
  if (op !== "condition" && op !== "math") return null;
  return (
    <section>
      <div className="flex items-end gap-2">
        <label className="flex-1">
          {op === "math" ? "运算方式" : "比较方式"}
          <NativeSelect
            aria-label={op === "math" ? "运算方式" : "比较方式"}
            className="w-full"
            value={node.operator ?? (op === "math" ? "+" : ">")}
            onChange={(e) => edit({ operator: e.target.value })}
          >
            {Object.entries(op === "math" ? mathOperators : comparisons).map(
              ([value, name]) => (
                <option key={value} value={value}>
                  {name} {value}
                </option>
              ),
            )}
          </NativeSelect>
        </label>
        {op === "condition" && (
          <label className="flex-1">
            阈值
            <Input
              type="number"
              step={1}
              min={-1e9}
              max={1e9}
              value={node.threshold ?? 0}
              onChange={(e) => edit({ threshold: Number(e.target.value) })}
            />
          </label>
        )}
      </div>
      {op === "condition" &&
        ["yes", "no"].map((side) => {
          const targets = graph.nodes.filter(
            (n) => n.when === node.id + "." + side,
          );
          return (
            <div className="omfi-row" key={side}>
              <b>{side === "yes" ? "是" : "否"}</b>
              <ArrowRight size={14} />
              <span>{targets.map((n) => n.name).join("、") || "未连接"}</span>
            </div>
          );
        })}
    </section>
  );
}

function Scheduling({ editor }: { editor: Editor }) {
  const { node, graph, onChange } = editor;
  const needs = node.needs ?? [];
  const choices = graph.nodes.filter(
    (n) =>
      !needs.includes(n.id) &&
      !connectionError(graph, n.id, "done", node.id, "needs"),
  );
  return (
    <section>
      {conditional(node) && (
        <div className="omfi-field">
          <h3>执行条件</h3>
          <Source
            editor={editor}
            p={{ key: "when", type: "branch", label: "执行条件" }}
          />
        </div>
      )}
      <h3>前置节点</h3>
      <p>只等待这些节点完成。已连接字段的来源会自动等待。</p>
      {needs.map((id) => {
        const name = graph.nodes.find((n) => n.id === id)?.name ?? id;
        return (
          <div className="omfi-row" key={id}>
            <span>{name}</span>
            <Button
              className="ml-auto"
              size="icon-xs"
              variant="ghost"
              aria-label={"取消等待 " + name}
              title="取消等待"
              onClick={() =>
                onChange(disconnect(graph, id, "done", node.id, "needs"))
              }
            >
              <X />
            </Button>
          </div>
        );
      })}
      {!!choices.length && (
        <NativeSelect
          size="sm"
          className="w-full"
          aria-label="添加前置节点"
          value=""
          onChange={(e) =>
            onChange(connect(graph, e.target.value, "done", node.id, "needs"))
          }
        >
          <option value="">＋ 添加前置节点</option>
          {choices.map((n) => (
            <option key={n.id} value={n.id}>
              {n.name}
            </option>
          ))}
        </NativeSelect>
      )}
    </section>
  );
}

export function stepLabel(step: NonNullable<Props["step"]>) {
  return reviewLabel(step) ?? stepStates[step.status] ?? step.status;
}
const stepStates: Record<string, string> = {
  pending: "未执行",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  skipped: "已跳过",
  waiting: "等待中",
  cancelled: "已停止",
  stopped: "已停止",
};
function Evidence({ step }: { step: NonNullable<Props["step"]> }) {
  return (
    <section className="omfi-evidence">
      <h3>
        试运行结果 <span data-status={step.status}>{stepLabel(step)}</span>{" "}
        <StepDuration step={step} />
      </h3>
      {step.error && <p className="omfi-error">{step.error}</p>}
      {step.status === "skipped" && <p>未命中此分支。</p>}
      {(["inputs", "output"] as const).map((k) => {
        const entries = orderedEntries(step[k]);
        return entries.length ? (
          <div key={k}>
            <h4>{k === "inputs" ? "实际输入" : "实际输出"}</h4>
            <dl>
              {entries.map(([name, value]) => (
                <div key={name}>
                  <dt title={name}>{name}</dt>
                  <dd>
                    {typeof value === "boolean"
                      ? value
                        ? "是"
                        : "否"
                      : typeof value === "string"
                        ? value
                        : JSON.stringify(value)}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ) : null;
      })}
      <FreezeButton step={step} />
    </section>
  );
}
