import { createContext, useContext, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ShieldCheck, Unplug } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { directory, route, type Draft, type Release } from "./documents";
import type { GraphNode, Port } from "./types";

export type Choice = components["schemas"]["WorkflowTool"];
type Access = components["schemas"]["WorkflowAccess"];
function useGrants(id: string, enabled = true) {
  return useQuery({
    queryKey: ["workflow-access", id],
    enabled,
    queryFn: ({ signal }) =>
      platformRequest<Access[]>(
        route(id) + "/access",
        "GET",
        undefined,
        signal,
      ),
  });
}
const Tools = createContext<{
  grant?: Access;
  grantStatus?: string;
  options: Choice[];
  resources?: components["schemas"]["WorkflowResources"];
  onConnect?: (name?: string, pick?: (tool: Choice) => void) => void;
  onAccess?: () => void;
  pending: boolean;
  error?: string;
}>({ options: [], pending: false });

export function useResources() {
  return useContext(Tools);
}

export function ToolLibrary({
  draftId,
  bindings,
  candidate,
  enabled,
  onAccess,
  onConnect,
  children,
}: {
  draftId: string;
  bindings?: string[];
  candidate?: string | null;
  enabled: boolean;
  onAccess?: () => void;
  onConnect?: (name?: string, pick?: (tool: Choice) => void) => void;
  children: ReactNode;
}) {
  const grants = useGrants(draftId, enabled && candidate !== undefined);
  const catalog = useQuery({
    queryKey: ["workflow-tools", draftId],
    enabled,
    queryFn: ({ signal }) =>
      platformRequest<Choice[]>(directory + "/tools", "GET", undefined, signal),
  });
  const summaries = useQuery({
    queryKey: ["workflow-resources", draftId, bindings],
    enabled,
    queryFn: ({ signal }) =>
      platformRequest<components["schemas"]["WorkflowResources"]>(
        route(draftId) + "/resources",
        "GET",
        undefined,
        signal,
      ),
  });
  return (
    <Tools.Provider
      value={{
        grant: grants.isError
          ? undefined
          : grants.data?.find((g) => g.version_id === candidate),
        grantStatus:
          candidate === undefined
            ? undefined
            : candidate === null
              ? "保存后核对授权"
              : grants.isError
                ? "未能核对授权"
                : grants.isLoading
                  ? "正在核对授权"
                  : "待授权",
        options: catalog.data ?? [],
        resources: summaries.data,
        onConnect,
        onAccess,
        pending: catalog.isLoading,
        error: catalog.error?.message ?? summaries.error?.message,
      }}
    >
      {children}
    </Tools.Provider>
  );
}

export function ToolFields({
  node,
  edit,
  disabled,
  compact,
}: {
  node: GraphNode;
  edit: (v: Partial<GraphNode>) => void;
  disabled?: boolean;
  compact?: boolean;
}) {
  const {
    options,
    pending,
    error,
    resources,
    onConnect,
    onAccess,
    grant,
    grantStatus,
  } = useContext(Tools);
  const name = compact ? node.name + "的" : "";
  if (node.operation === "subflow") {
    const choices = resources?.subflows ?? [];
    const pinned = node.subflow;
    const known = choices.some(
      (item) =>
        item.version_id === pinned?.version_id &&
        item.workflow_id === pinned?.workflow_id,
    );
    return (
      <label>
        已发布的工作流
        <NativeSelect
          className="w-full"
          size="sm"
          aria-label={name + "子流程版本"}
          disabled={disabled || pending}
          value={pinned?.version_id ?? ""}
          onChange={(e) => {
            const selected = choices.find(
              (item) => item.version_id === e.target.value,
            );
            edit({ subflow: selected ?? null, fields: {} });
          }}
        >
          <option value="">选择工作流</option>
          {pinned && !known && (
            <option value={pinned.version_id}>
              {pinned.name} · {pinned.version_id.slice(0, 8)}（已固定）
            </option>
          )}
          {choices.map((item) => (
            <option key={item.version_id} value={item.version_id}>
              {item.name} · {item.version_id.slice(0, 8)}
            </option>
          ))}
        </NativeSelect>
        {!compact && (
          <span className="text-xs text-muted-foreground">
            {error
              ? "暂时无法读取工作流。"
              : "固定使用所选版本。更换版本会清空本节点的输入连线。子流程须保持上架和授权。"}
          </span>
        )}
      </label>
    );
  }
  if (node.operation === "extract")
    return (
      <>
        <label>
          JSON 字段名
          <Input
            aria-label={name + "JSON 字段名"}
            placeholder="available_boxes"
            maxLength={128}
            value={node.content ?? ""}
            disabled={disabled}
            onChange={(e) => edit({ content: e.target.value })}
          />
        </label>
        <label>
          结果类型
          <NativeSelect
            className="w-full"
            size="sm"
            aria-label={name + "结果类型"}
            disabled={disabled}
            value={node.result_kind ?? "text"}
            onChange={(e) =>
              edit({ result_kind: e.target.value as GraphNode["result_kind"] })
            }
          >
            <option value="text">文本</option>
            <option value="integer">整数</option>
            <option value="boolean">布尔</option>
          </NativeSelect>
        </label>
      </>
    );
  const current = node.tool;
  function choose(tool?: Choice) {
    if (tool?.key !== current?.key)
      edit({ tool: tool ?? null, fields: {}, constants: {} });
  }
  const stale = current && !options.find((t) => t.key === current.key);
  return (
    <>
      <label>
        连接与工具
        <NativeSelect
          className="w-full"
          size="sm"
          aria-label={name + "连接与工具"}
          disabled={disabled || pending}
          value={current?.key ?? ""}
          onChange={(e) => {
            const tool = options.find((t) => t.key === e.target.value);
            choose(tool);
          }}
        >
          <option value="">{pending ? "读取工具…" : "选择已检测的工具"}</option>
          {stale && (
            <option disabled value={current.key}>
              {current.connection} · {current.name}（请重选）
            </option>
          )}
          {options.map((t) => (
            <option key={t.key} value={t.key}>
              {t.connection} · {t.name}
            </option>
          ))}
        </NativeSelect>
      </label>
      {grantStatus && current && !pending && (
        <small className="text-xs text-muted-foreground">
          {stale
            ? "连接或工具已变化，请重选"
            : grant?.tools[node.id]?.key === current.key
              ? "当前版本已授权"
              : grantStatus}
        </small>
      )}
      {onConnect && (!compact || !options.length) && (
        <div className="flex flex-wrap gap-1">
          <Button
            size="sm"
            variant="outline"
            disabled={disabled}
            onClick={() => onConnect(current?.connection, choose)}
          >
            {options.length ? "管理与检测连接" : "添加或检测连接"}
          </Button>
          {onAccess && current && !compact && (
            <Button
              size="sm"
              variant="ghost"
              disabled={disabled}
              onClick={onAccess}
            >
              版本授权
            </Button>
          )}
        </div>
      )}
      {error ? (
        <p role="alert">{error}</p>
      ) : !pending && !options.length ? (
        <p>请先检测连接。当前支持文本、整数和布尔参数。</p>
      ) : !compact && current ? (
        <>
          {resources?.tools?.[current.key]?.description && (
            <p>{resources.tools[current.key].description}</p>
          )}
          <p>
            更换工具会清空参数。固定值会随流程保存和导出，请把鉴权信息填在连接里。
          </p>
        </>
      ) : null}
    </>
  );
}

export function ToolAccess({
  doc,
  published,
}: {
  doc: Draft;
  published?: Release;
}) {
  const cache = useQueryClient();
  const path = route(doc.id) + "/access";
  const queryKey = ["workflow-access", doc.id];
  const { options, pending } = useContext(Tools);
  const grants = useGrants(doc.id);
  const [confirm, setConfirm] = useState<string>();
  const [message, tell] = useState("");
  const action = useMutation({
    mutationFn: async (
      request:
        | { grant: string; emergency: boolean }
        | { version: string; tools: Record<string, string> },
    ) => {
      if ("grant" in request) {
        const { stopping } = await platformRequest<{ stopping: number }>(
          path + "/" + request.grant + "?emergency=" + request.emergency,
          "DELETE",
        );
        return stopping
          ? "已撤销，正在停止 " + stopping + " 组任务。"
          : "已撤销授权。";
      }
      await platformRequest(path, "POST", {
        revision: doc.revision,
        version_id: request.version,
        tools: request.tools,
      });
      return "版本已授权。需要单次审批的工具仍会在执行前询问。";
    },
    onMutate: () => tell(""),
    onSuccess: async (text) => {
      setConfirm(undefined);
      tell(text);
      await Promise.all([
        cache.invalidateQueries({ queryKey }),
        cache.invalidateQueries({ queryKey: ["agents", "workflows"] }),
      ]);
    },
  });
  if (grants.isError) return <p role="alert">{grants.error.message}</p>;
  if (!grants.data) return <p>正在核对版本授权…</p>;
  const versions = [
    { id: doc.candidate_id, graph: doc.graph },
    ...(published && published.id !== doc.candidate_id ? [published] : []),
  ];
  const available = versions
    .map((v) => ({
      ...v,
      nodes: v.graph.nodes.filter((n) => n.operation === "mcp" && n.tool),
    }))
    .filter((v) => v.nodes.length);
  const all = grants.data;
  return (
    <div className="space-y-3">
      {!available.length && <p>当前草稿没有选定的 MCP 工具。</p>}
      {available.map((v) => {
        const stale = v.nodes.some(
          (n) => !options.some((t) => t.key === n.tool?.key),
        );
        return (
          <section key={v.id} className="space-y-2 rounded-lg border p-3">
            <strong>
              {v.id === doc.candidate_id ? "当前候选" : "当前发布"} ·{" "}
              {v.id.slice(0, 8)}
            </strong>
            {v.nodes.map((n) => (
              <div key={n.id} className="space-y-1 text-sm">
                <p>
                  {n.name} · {n.tool?.connection} / <code>{n.tool?.name}</code>
                </p>
                <FixedValues node={n} />
                {Object.entries(n.fields).map(([key, ref]) => (
                  <p className="text-xs text-muted-foreground" key={key}>
                    <code>{key}</code> ← <code>{ref || "未连接"}</code>
                  </p>
                ))}
              </div>
            ))}
            {stale && !pending && (
              <p role="alert">连接或目录已更改，请在节点中重新选择工具。</p>
            )}
            {!all.some((a) => a.version_id === v.id) && (
              <Button
                size="sm"
                disabled={stale || pending || action.isPending}
                onClick={() =>
                  action.mutate({
                    version: v.id,
                    tools: Object.fromEntries(
                      v.nodes.map((n) => [n.id, n.tool!.key]),
                    ),
                  })
                }
              >
                <ShieldCheck />
                {v.id === doc.candidate_id
                  ? "确认授权当前版本"
                  : "授权已发布版本"}
              </Button>
            )}
          </section>
        );
      })}
      {all.map((a) => (
        <section key={a.grant_id} className="space-y-2 rounded-lg border p-3">
          <p className="font-medium">
            已授权 · {a.version_id.slice(0, 8)}{" "}
            {a.version_id === doc.current_version
              ? "当前发布"
              : a.version_id === doc.candidate_id
                ? "当前候选"
                : "历史版本"}
          </p>
          <p className="text-xs">
            {Object.values(a.tools)
              .map((t) => t.connection + " / " + t.name)
              .join("、")}
          </p>
          {confirm === a.grant_id ? (
            <>
              <p className="text-xs">
                撤销后，旧任务不能再调用此授权。紧急撤销还会请求停止使用该授权的任务树。已发生的外部操作无法撤回。
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={action.isPending}
                  onClick={() => setConfirm(undefined)}
                >
                  取消
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={action.isPending}
                  onClick={() =>
                    action.mutate({ grant: a.grant_id, emergency: false })
                  }
                >
                  只撤销授权
                </Button>
                <Button
                  size="sm"
                  variant="destructive"
                  disabled={action.isPending}
                  onClick={() =>
                    action.mutate({ grant: a.grant_id, emergency: true })
                  }
                >
                  撤销并停止相关任务
                </Button>
              </div>
            </>
          ) : (
            <Button
              size="sm"
              variant="outline"
              disabled={action.isPending}
              onClick={() => setConfirm(a.grant_id)}
            >
              <Unplug />
              撤销授权
            </Button>
          )}
        </section>
      ))}
      {action.error && <p role="alert">{action.error.message}</p>}
      {message && <p role="status">{message}</p>}
    </div>
  );
}

export function FixedValues({ node }: { node: GraphNode }) {
  return (
    <>
      {Object.entries(node.constants ?? {}).map(([key, v]) => (
        <p
          className="text-xs text-muted-foreground [overflow-wrap:anywhere]"
          key={key}
        >
          <code>{key}</code> · 固定值 <code>{JSON.stringify(v)}</code>
        </p>
      ))}
    </>
  );
}
export function McpParameter({
  node,
  edit,
  port,
  children,
}: {
  node: GraphNode;
  edit: (patch: Partial<GraphNode>) => void;
  port: Port;
  children: ReactNode;
}) {
  const { resources } = useResources();
  if (node.operation !== "mcp" || !node.tool) return children;
  const { key, type } = port;
  const hint = resources?.tools?.[node.tool.key]?.parameters?.[key];
  const fixed = Object.hasOwn(node.constants ?? {}, key);
  const value = node.constants?.[key];
  const update = (value: string | number | boolean | undefined) => {
    const fields = { ...node.fields },
      constants = { ...node.constants };
    delete fields[key];
    if (value === undefined) delete constants[key];
    else constants[key] = value;
    edit({ fields, constants });
  };
  return (
    <>
      {hint && <p>{hint}</p>}
      <div className="flex gap-1" role="group" aria-label={key + " 参数方式"}>
        {["上游字段", "固定值"].map((title, i) => (
          <Button
            type="button"
            key={title}
            size="xs"
            variant={fixed === !!i ? "secondary" : "ghost"}
            aria-pressed={fixed === !!i}
            onClick={() => {
              if (fixed !== !!i)
                update(i ? (type === "boolean" ? false : "") : undefined);
            }}
          >
            {title}
          </Button>
        ))}
      </div>
      {!fixed ? (
        children
      ) : type === "boolean" ? (
        <NativeSelect
          className="w-full"
          size="sm"
          aria-label={key + " 固定值"}
          value={String(value)}
          onChange={(e) => update(e.target.value === "true")}
        >
          <option value="false">false · 否</option>
          <option value="true">true · 是</option>
        </NativeSelect>
      ) : (
        <Input
          type={type === "integer" ? "number" : "text"}
          aria-label={key + " 固定值"}
          min={-1e9}
          max={1e9}
          step={1}
          maxLength={4000}
          value={String(value ?? "")}
          placeholder={type === "integer" ? "请输入整数" : "请输入普通文本"}
          onChange={(e) => {
            const raw = e.target.value;
            update(type === "integer" && raw !== "" ? Number(raw) : raw);
          }}
        />
      )}
    </>
  );
}
