import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogHeader,
} from "@/components/ui/dialog";
import { platformRequest } from "@/lib/platform";
import { route, type Draft, type Release, type Trial } from "./documents";
import { Fields, useDetail } from "./Playground";
import type { WorkflowGraph } from "./types";
import type { PublishedAgent } from "../catalog";
import { ToolAccess, FixedValues } from "./ToolAccess";
import { titles } from "./nodes";

export type Modal =
  "edit" | "access" | "history" | "publish" | "unpublish" | "help" | "discard";
const headings = {
  access: [
    "MCP 工具授权",
    "核对本版本能使用的个人连接、工具和参数来源。试跑也会实际调用。单次审批和撤权规则仍然生效。",
  ],
  edit: ["工作流信息", "主助手根据名称和描述选择已发布的工作流。"],
  history: ["版本历史", "复制旧版本将覆盖当前草稿，重新试跑和发布后才会生效。"],
  publish: [
    "确认发布",
    "仅本人可调用。发布后主助手可以发现并使用它，已受理的任务沿用原版本。",
  ],
  unpublish: [
    "下架工作流？",
    "主助手将无法发起新任务，已受理的任务和历史版本会保留。",
  ],
  help: ["快捷键", "在画布或组件库内使用。"],
  discard: ["离开未保存的草稿？", "本地修改会丢失，建议先导出 JSON。"],
};
function config(node: WorkflowGraph["nodes"][number]) {
  const sorted = (data: Record<string, unknown>) =>
    Object.entries(data).sort(([a], [b]) => a.localeCompare(b));
  return JSON.stringify([
    node.name,
    node.operation,
    node.content ?? "",
    node.threshold ?? 0,
    node.operator ?? ">",
    node.tool?.key,
    node.result_kind ?? "text",
    node.subflow?.workflow_id,
    node.subflow?.version_id,
    node.binding?.agent_id,
    node.binding?.version_id,
    node.when,
    sorted(node.inputs ?? {}),
    sorted(node.fields),
    sorted(node.constants ?? {}),
    node.needs ?? [],
  ]);
}
function compare(graph: WorkflowGraph, version: WorkflowGraph) {
  const diffs: string[] = [];
  if (graph.name !== version.name || graph.description !== version.description)
    diffs.push("名称或描述");
  for (const n of graph.nodes) {
    const prev = version.nodes.find((p) => p.id === n.id);
    if (!prev) diffs.push("新增 " + n.name);
    else if (config(prev) !== config(n)) diffs.push("修改 " + n.name);
  }
  for (const n of version.nodes)
    if (!graph.nodes.some((p) => p.id === n.id)) diffs.push("移除 " + n.name);
  return diffs.join("、") || "执行配置一致";
}
function Bindings({
  graph,
  agents,
}: {
  graph: WorkflowGraph;
  agents: PublishedAgent[];
}) {
  return (
    <div className="space-y-1 text-xs">
      {graph.nodes.map(
        (n) =>
          n.tool && (
            <div key={n.id}>
              <p>
                {n.name} · {n.tool.connection} / {n.tool.name}
              </p>
              <FixedValues node={n} />
            </div>
          ),
      )}
      {graph.nodes.map(
        (n) =>
          n.subflow && (
            <p key={n.id}>
              {n.name} · {n.subflow.name} · {n.subflow.version_id.slice(0, 8)}
            </p>
          ),
      )}
      {graph.nodes.map(
        (n) =>
          n.binding && (
            <p key={n.id}>
              {n.name} ·{" "}
              {agents.find((a) => a.id === n.binding?.agent_id)?.name ??
                titles[n.operation]}{" "}
              · {n.binding.version_id.slice(0, 8)}
            </p>
          ),
      )}
    </div>
  );
}

export function ReleaseDialog({
  modal,
  doc,
  runs,
  selectedTrial,
  busy,
  agents,
  error,
  onClose,
  onEdit,
  onRestore,
  onConfirm,
  onTest,
  onDiscard,
}: {
  modal: Modal;
  doc: Draft;
  runs: Trial[];
  selectedTrial?: string;
  busy: boolean;
  agents: PublishedAgent[];
  error: string;
  onClose: () => void;
  onEdit: (g: WorkflowGraph) => void;
  onRestore: (g: WorkflowGraph) => void;
  onConfirm: (proof?: Trial) => void;
  onTest: () => void;
  onDiscard: () => void;
}) {
  const { graph } = doc;
  const [name, setName] = useState(graph.name);
  const [desc, setDesc] = useState(graph.description);
  const history = useQuery({
    queryKey: ["flow-history", doc.id, doc.revision],
    enabled: modal === "history" || modal === "publish" || modal === "access",
    queryFn: () => platformRequest<Release[]>(route(doc.id) + "/versions"),
  });
  const current = history.data?.find((r) => r.current);
  const proofs = runs.filter(
    (r) =>
      r.current_format &&
      r.candidate_id === doc.candidate_id &&
      r.scope === "whole" &&
      r.status === "succeeded",
  );
  const [chosen, pick] = useState(selectedTrial);
  const proof = proofs.find((r) => r.id === chosen) ?? proofs[0];
  const checked = useDetail(modal === "publish" ? proof?.id : undefined);
  const [title, subtitle] = headings[modal];
  const unchanged = doc.candidate_id === doc.current_version;
  return (
    <Dialog open onOpenChange={(b) => !b && !busy && onClose()}>
      <DialogContent className="sm:max-w-lg [overflow-wrap:anywhere]">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{subtitle}</DialogDescription>
        </DialogHeader>
        {modal === "access" && <ToolAccess doc={doc} published={current} />}
        {modal === "edit" && (
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (name.trim())
                onEdit({
                  ...graph,
                  name: name.trim(),
                  description: desc.trim(),
                });
            }}
          >
            <label className="block space-y-1">
              名称
              <Input
                maxLength={100}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label className="block space-y-1">
              描述
              <textarea
                rows={4}
                className="block w-full rounded-lg border p-2"
                maxLength={1000}
                value={desc}
                placeholder="什么情况下使用，有哪些必要输入，会交付什么结果？"
                onChange={(e) => setDesc(e.target.value)}
              />
            </label>
            <Button className="float-right" disabled={!name.trim()}>
              应用
            </Button>
          </form>
        )}
        {modal === "help" && (
          <dl className="space-y-2">
            {[
              ["撤销 / 重做", "⌘ 或 Ctrl + Z / Shift + Z"],
              ["保存", "⌘ 或 Ctrl + S"],
              ["搜索组件", "/"],
              ["多选", "Shift 拖动框选"],
              ["复制 / 粘贴 / 创建副本", "⌘ 或 Ctrl + C / V / D"],
              ["全选", "⌘ 或 Ctrl + A"],
              ["删除所选", "Delete / Backspace"],
              ["适应画布 / 原始大小", "1 / 0"],
            ].map(([a, b]) => (
              <div key={a} className="flex justify-between">
                <dt>{a}</dt>
                <dd>{b}</dd>
              </div>
            ))}
          </dl>
        )}
        {modal === "history" &&
          (history.isPending ? (
            <p>正在读取…</p>
          ) : history.data?.length ? (
            history.data.map((r, i) => (
              <section key={r.id} className="space-y-2 rounded-lg border p-3">
                <strong>
                  v{history.data.length - i} · {r.graph.name}{" "}
                  {r.current && " · 当前发布"}
                </strong>
                <p className="text-xs text-muted-foreground">
                  {r.id.slice(0, 8)} · {new Date(r.created_at).toLocaleString()}
                </p>
                <Bindings graph={r.graph} agents={agents} />
                <p>草稿相对该版本的变化 · {compare(graph, r.graph)}</p>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => onRestore(r.graph)}
                >
                  复制到草稿
                </Button>
              </section>
            ))
          ) : (
            <p>还没有发布记录。</p>
          ))}
        {modal === "publish" && (
          <>
            <div className="space-y-2 rounded-lg border p-3">
              <strong>
                {graph.name} · 草稿 {doc.candidate_id.slice(0, 8)}
              </strong>
              <p>{graph.description}</p>
              <Bindings graph={graph} agents={agents} />
              {current && <p>相对当前版本 · {compare(graph, current.graph)}</p>}
            </div>
            {unchanged ? (
              <p>当前草稿已发布。</p>
            ) : proof ? (
              <>
                <label>
                  选择成功的完整试跑
                  <NativeSelect
                    className="mt-2 w-full"
                    value={proof.id}
                    onChange={(e) => pick(e.target.value)}
                  >
                    {proofs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {new Date(r.created_at).toLocaleString()} ·{" "}
                        {r.id.slice(0, 8)}
                      </option>
                    ))}
                  </NativeSelect>
                </label>
                <Fields data={proof.inputs} />
                <p className="max-h-52 overflow-auto rounded-lg bg-muted p-3 whitespace-pre-wrap">
                  {proof.result}
                </p>
                {checked.data?.workflow_steps && (
                  <p>
                    本次试跑跳过的步骤 ·{" "}
                    {checked.data.workflow_steps
                      .filter((s) => s.status === "skipped")
                      .map((s) => s.name)
                      .join("、") || "无"}
                  </p>
                )}
                <Button
                  disabled={
                    busy ||
                    checked.data?.status !== "succeeded" ||
                    !history.isSuccess
                  }
                  onClick={() => onConfirm(proof)}
                >
                  确认发布到我的工作流
                </Button>
              </>
            ) : (
              <>
                <p>
                  当前草稿还没有成功的完整试跑。请用当前版本试跑完整流程。局部试跑和旧版本记录不能用于发布。
                </p>
                <Button onClick={onTest}>试完整流程</Button>
              </>
            )}
          </>
        )}
        {modal === "unpublish" && (
          <Button
            disabled={busy}
            variant="destructive"
            onClick={() => onConfirm()}
          >
            确认下架
          </Button>
        )}
        {modal === "discard" && (
          <Button variant="destructive" onClick={onDiscard}>
            放弃本地修改并离开
          </Button>
        )}
        {(error || history.error || checked.error) && (
          <p role="alert" className="text-destructive">
            {error || history.error?.message || checked.error?.message}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
