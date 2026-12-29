import { useState } from "react";
import {
  Play,
  RotateCcw,
  ArrowRight,
  CheckCircle2,
  GitBranch,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Dialog,
  DialogHeader,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  labels,
  versions,
  parents,
  sortSteps,
  step,
  fingerprint,
  type Graph,
  type Kind,
} from "./graph";
import type { Sample, Trial } from "./trial";
export type TrialRecord = { run: Trial; names: Partial<Record<Kind, string>> };
export type Release = { graph: Graph; proof: Trial };
export function TestDialog({
  g,
  scope,
  target,
  order,
  run,
  close,
}: {
  g: Graph;
  scope: Trial["scope"];
  target: Kind;
  order: Sample;
  run: (order: Sample, custom: Record<string, string>) => void;
  close: () => void;
}) {
  const [values, change] = useState(order);
  const [local, setFields] = useState<Record<string, string>>({});
  const only = scope === "only";
  const node = step(g, target)!;
  const ids = parents(g, target);
  const included = sortSteps(g).filter(
    (s) => scope === "whole" || s.id === target || (!only && ids.has(s.id)),
  );
  const stock = included.some((s) => s.id === "stock");
  const input = step(g, "input");
  const fields = only && target !== "input" ? Object.keys(node.fields) : [];
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
    >
      <DialogContent className="wf-popup sm:max-w-md">
        <DialogHeader>
          <DialogTitle>
            {only
              ? "仅测本节点"
              : scope === "until"
                ? "运行到这里"
                : "整图试跑"}{" "}
            · {only || scope === "until" ? node.name : g.title}
          </DialogTitle>
          <DialogDescription>
            {only
              ? "只用下方样例，跳过全部上游。"
              : "按画布定义执行，未选中的分支会标为跳过。"}{" "}
            仅在当前页面模拟，不调用模型或 MCP。
          </DialogDescription>
        </DialogHeader>
        {scope === "until" && (
          <div className="wf-preview-scope">
            <strong>包含以下节点，按依赖关系执行</strong>
            <p>{included.map((n) => n.name).join("、")}</p>
          </div>
        )}
        {(!only || target === "input") && (
          <>
            <div className="wf-row wf-samples">
              <strong>订单样例</strong>
              {["38", "36", "2"].map((n) => (
                <button
                  key={n}
                  data-current={values.cups === n && values.capacity === "9"}
                  onClick={() => change({ ...values, cups: n, capacity: "9" })}
                >
                  {n} 杯
                </button>
              ))}
            </div>
            <div className="wf-columns">
              {(["cups", "capacity"] as const).map((key) => (
                <label key={key}>
                  {labels[key]}
                  <Input
                    className="wf-input"
                    inputMode="numeric"
                    value={values[key]}
                    onChange={(ev) =>
                      change({ ...values, [key]: ev.target.value })
                    }
                  />
                </label>
              ))}
            </div>
            {input?.warehouse && (
              <label>
                仓库
                <Input
                  className="wf-input"
                  value={values.warehouse}
                  onChange={(ev) =>
                    change({ ...values, warehouse: ev.target.value })
                  }
                />
              </label>
            )}
          </>
        )}
        {only && target === "merge" && <p>两项中只填写命中分支的值。</p>}
        {fields.map((key) => (
          <label key={key}>
            {labels[key]}
            <Input
              placeholder={"手填" + labels[key]}
              className="wf-input"
              value={local[key] ?? ""}
              onChange={(ev) => setFields({ ...local, [key]: ev.target.value })}
            />
          </label>
        ))}
        {only && target === "full" && <p>直接返回“{node.content}”。</p>}
        {stock && (
          <div className="wf-fixture">
            <div className="wf-row">
              <strong>库存助手 · 模拟返回</strong>
              <small>仅供试跑</small>
            </div>
            <div className="wf-columns">
              <label>
                响应方式
                <NativeSelect
                  className="wf-select"
                  value={values.mode}
                  onChange={(ev) =>
                    change({
                      ...values,
                      mode: ev.target.value as Sample["mode"],
                    })
                  }
                >
                  <option value="ok">正常返回</option>
                  <option value="waiting">等待库存</option>
                  <option value="failed">查询失败</option>
                  <option value="invalid">缺少字段</option>
                </NativeSelect>
              </label>
              <label>
                可用箱数
                <Input
                  className="wf-input"
                  inputMode="numeric"
                  value={values.stock}
                  disabled={["failed", "invalid"].includes(values.mode)}
                  onChange={(ev) =>
                    change({ ...values, stock: ev.target.value })
                  }
                />
              </label>
            </div>
          </div>
        )}
        <div className="wf-actions">
          <Button variant="outline" onClick={close}>
            取消
          </Button>
          <Button onClick={() => run(values, local)}>
            <Play />
            开始模拟
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
function agents(g: Graph) {
  return (
    g.steps
      .flatMap((s) => (s.version ? [versions[s.version]] : []))
      .join("、") || "纯规则"
  );
}
export function VersionsDialog({
  g,
  runs,
  releases,
  close,
  publish,
  restore,
  history,
  tryIt,
  validFrom,
}: {
  validFrom: number;
  g: Graph;
  runs: TrialRecord[];
  releases: Release[];
  close: () => void;
  publish: (run: Trial) => void;
  restore: (g: Graph) => void;
  history: boolean;
  tryIt: () => void;
}) {
  const candidates = runs
    .slice(0, runs.length - validFrom)
    .filter(
      ({ run }) =>
        run.scope === "whole" &&
        run.status === "succeeded" &&
        run.signature === fingerprint(g),
    );
  const [index, pick] = useState(0);
  const proof = candidates[index]?.run;
  const past = releases.at(-1)?.graph;
  const same = past && fingerprint(past) === fingerprint(g);
  return (
    <Dialog
      open
      onOpenChange={(v) => {
        if (!v) close();
      }}
    >
      <DialogContent className="wf-popup sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{history ? "版本历史" : "确认模拟发布"}</DialogTitle>
          <DialogDescription>
            仅在本页保留。刷新后重置，不会发布到智能体库或改变真实订单。
          </DialogDescription>
        </DialogHeader>
        {history ? (
          <>
            <h3>当前草稿 · {g.title}</h3>
            <p>{agents(g)}</p>
            {!past && <p>还没有模拟发布的版本。</p>}
            {releases
              .map(({ graph, proof: trial }, i) => (
                <div key={i} className="wf-version">
                  <div className="wf-row">
                    <strong>
                      v{i + 1} · {graph.title}
                    </strong>
                    {i === releases.length - 1 && <small>当前模拟版本</small>}
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => restore(graph)}
                    >
                      <RotateCcw />
                      复制到草稿
                    </Button>
                  </div>
                  <p>{agents(graph)}</p>
                  <p>{trial.summary}</p>
                </div>
              ))
              .reverse()}
          </>
        ) : (
          <>
            <div className="wf-row">
              <h2>{g.title}</h2>
              <span className="wf-tag">v{releases.length + 1} · 仅本人</span>
            </div>
            <div className="wf-version">
              <h4>固定的助手版本</h4>
              <p>{agents(g)}</p>
              {past && (
                <p>
                  上版 v{releases.length} 使用 {agents(past)}
                  。本次只影响后续新订单。
                </p>
              )}
            </div>
            {same ? (
              <p>草稿与当前模拟版本一致。</p>
            ) : proof ? (
              <>
                <label>
                  选择本次草稿的整图试跑
                  <NativeSelect
                    className="wf-select"
                    value={index}
                    onChange={(ev) => pick(Number(ev.target.value))}
                  >
                    {candidates.map(({ run }, i) => (
                      <option key={i} value={i}>
                        第 {runs.length - runs.findIndex((r) => r.run === run)}{" "}
                        次 · {run.sample.cups} 杯，每箱 {run.sample.capacity} 杯
                      </option>
                    ))}
                  </NativeSelect>
                </label>
                <div className="wf-ok">
                  <CheckCircle2 size={18} />
                  {proof.summary}
                </div>
                <div className="wf-version">
                  <h4>
                    <GitBranch size={15} />
                    所选试跑的覆盖范围
                  </h4>
                  <p>
                    已执行 ·{" "}
                    {proof.logs
                      .filter((l) => l.state === "succeeded")
                      .map((l) => step(g, l.id)?.name)
                      .join("、")}
                  </p>
                  <p>
                    未覆盖 ·{" "}
                    {proof.logs
                      .filter((l) => l.state === "skipped")
                      .map((l) => step(g, l.id)?.name)
                      .join("、") || "无"}
                  </p>
                </div>
              </>
            ) : (
              <p>
                当前草稿尚未成功完成整图试跑。单节点测试、局部试跑和其他草稿的记录不能使用。
              </p>
            )}
            <div className="wf-actions">
              <Button variant="outline" onClick={close}>
                取消
              </Button>
              {proof || same ? (
                <Button
                  disabled={same || !proof}
                  onClick={() => publish(proof)}
                >
                  确认模拟发布
                  <ArrowRight />
                </Button>
              ) : (
                <Button onClick={tryIt}>
                  去整图试跑
                  <Play />
                </Button>
              )}
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
