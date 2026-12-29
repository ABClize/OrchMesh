import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Boxes, PackageCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import { type PublishedAgent, useCatalogAction } from "./catalog";
import { McpAccess } from "./McpAccess";
import { Drafts } from "./workflow/Drafts";

type Flow = components["schemas"]["WorkflowInfo"];
const roles = [
  ["stock", "库存助手"],
  ["packaging", "包装助手"],
] as const;

function BindAgents({
  agents,
  flow,
}: {
  agents: PublishedAgent[];
  flow?: Flow;
}) {
  const [choices, setChoices] = useState({ stock: "", packaging: "" });
  const { busy, error, action } = useCatalogAction();
  const stock = agents.find((a) => a.published_version === choices.stock);
  const packaging = agents.find(
    (a) => a.published_version === choices.packaging,
  );
  const binding = (agent: PublishedAgent) => ({
    agent_id: agent.id,
    version_id: agent.published_version,
  });
  const unchanged = flow?.bindings.every(
    (b) => b.version_id === choices[b.node_id as keyof typeof choices],
  );
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        {roles.map(([key, label]) => (
          <label key={key} className="min-w-0 space-y-1 text-sm font-medium">
            <span>{label}</span>
            <NativeSelect
              aria-label={label}
              className="w-full"
              value={choices[key]}
              disabled={busy}
              onChange={(e) =>
                setChoices({ ...choices, [key]: e.target.value })
              }
            >
              <option value="">选择已发布版本</option>
              {agents
                .filter(
                  (a) =>
                    key !== "stock" ||
                    a.mcp_count ||
                    a.tools.includes("execution"),
                )
                .map((a) => (
                  <option value={a.published_version} key={a.id}>
                    {a.name} · {a.published_version.slice(0, 8)}
                  </option>
                ))}
            </NativeSelect>
          </label>
        ))}
      </div>
      <p className="text-sm text-muted-foreground">
        库存助手需要通过 MCP 或文件交付含 <code>available_boxes</code> 的可核验
        JSON。包装助手只接收杯数、容量和装箱结果。启用后仅你可调用，两个版本都会固定。
      </p>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button
        disabled={busy || !stock || !packaging || unchanged}
        onClick={() => {
          if (stock && packaging)
            void action(() =>
              platformRequest("/workflows/shipping", "POST", {
                stock: binding(stock),
                packaging: binding(packaging),
                expected_version_id: flow?.version_id ?? null,
              }),
            );
        }}
      >
        {busy ? "保存中…" : flow ? "确认更换版本" : "启用出货复核"}
      </Button>
    </div>
  );
}

export function WorkflowLibrary({
  agents,
  ownerId,
}: {
  agents: PublishedAgent[];
  ownerId: string;
}) {
  const query = useQuery({
    queryKey: ["agents", "workflows", ownerId],
    queryFn: ({ signal }) =>
      platformRequest<Flow[]>("/workflows", "GET", undefined, signal),
  });
  if (query.error)
    return (
      <p role="alert">
        {query.error.message}{" "}
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
        >
          重试
        </Button>
      </p>
    );
  if (!query.data) return <p role="status">正在读取工作流…</p>;
  const packing = query.data.find((f) => f.workflow_id === "packing");
  const flow = query.data.find((f) => f.workflow_id === "shipping");
  return (
    <div className="mx-auto grid w-full max-w-3xl gap-4">
      <Drafts ownerId={ownerId} agents={agents} flows={query.data} />
      {packing && (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <Boxes size={18} />
              {packing.name}
              <span className="ml-auto text-xs font-normal text-muted-foreground">
                {packing.version_id}
              </span>
            </CardTitle>
            <CardDescription>{packing.description}</CardDescription>
          </CardHeader>
          <CardContent>
            <p className="rounded-lg bg-muted/50 p-3 text-sm">
              在对话中试试「用装箱复核流程检查 38 杯订单，每箱 9 杯」。
            </p>
          </CardContent>
        </Card>
      )}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <PackageCheck size={18} />
            出货复核
            <span
              role="status"
              className="ml-auto text-xs font-normal text-muted-foreground"
            >
              {flow
                ? (flow.available ? "已启用" : "依赖不可用") +
                  " · " +
                  flow.version_id.slice(0, 8)
                : "待配置"}
            </span>
          </CardTitle>
          <CardDescription>
            按杯数和每箱容量计算箱数，查询指定仓库的库存。尾箱有空位时，同时请包装助手复核。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {flow && (
            <>
              {flow.bindings.map((b) => (
                <div
                  key={b.node_id}
                  className="flex flex-wrap items-center justify-between gap-2 text-sm"
                >
                  <span>
                    {b.node_id === "stock" ? "库存" : "包装"} · {b.name} ·{" "}
                    {b.version_id.slice(0, 8)}
                    {!b.available && " · 请检查授权或版本"}
                  </span>
                  {b.needs_consent && (
                    <McpAccess
                      pinned
                      agent={{
                        id: b.agent_id,
                        name: b.name,
                        published_version: b.version_id,
                      }}
                    />
                  )}
                </div>
              ))}
              {flow.available && (
                <p className="rounded-lg bg-muted/50 p-3 text-sm">
                  在对话中试试「用出货复核检查东仓 38 杯订单，每箱 9 杯」。
                </p>
              )}
            </>
          )}
          {!!flow?.previous_access?.length && (
            <section className="space-y-2 border-t pt-3 text-sm">
              <h4 className="font-medium">曾绑定的智能体授权</h4>
              {flow.previous_access.map((entry) => (
                <div
                  key={entry.grant_id}
                  className="flex flex-wrap items-center justify-between gap-2"
                >
                  <span>
                    {entry.name} · {entry.version_id.slice(0, 8)}
                  </span>
                  <McpAccess
                    agent={{
                      id: entry.agent_id,
                      name: entry.name,
                      published_version: entry.version_id,
                    }}
                    previousGrant={entry.grant_id}
                  />
                </div>
              ))}
            </section>
          )}
          {flow ? (
            <details key={flow.version_id}>
              <summary className="mb-3 cursor-pointer text-sm">
                更换绑定的智能体版本
              </summary>
              <BindAgents agents={agents} flow={flow} />
            </details>
          ) : (
            <BindAgents agents={agents} />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
