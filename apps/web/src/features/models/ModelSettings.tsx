import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Pencil, CheckCircle2 } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardAction,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { LoadingNotice } from "@/components/loading-notice";
import { platformRequest as request } from "@/lib/platform";
import { ModelEditor } from "./ModelEditor";
import { SearchEditor } from "./SearchEditor";
import { effortNames, type Profile, type Catalog, type Search } from "./types";

function describeEfforts(profile: Profile) {
  if (
    profile.reasoning_efforts &&
    !Object.keys(profile.reasoning_efforts).length
  )
    return "已隐藏选项，使用模型默认设置";
  const levels = profile.supported_efforts.length
    ? profile.supported_efforts
    : Object.keys(profile.reasoning_efforts ?? {});
  return levels.length
    ? levels.map((level) => effortNames[level] ?? level).join(" / ")
    : "暂无可选的思考强度";
}
export function ModelSettings() {
  const query = useQueryClient();
  const [editing, setEditing] = useState<Profile | null>(null);
  const [editingSearch, setEditingSearch] = useState<Search | null>(null);
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState("");
  const catalog = useQuery({
    queryKey: ["model-settings"],
    queryFn: ({ signal }) =>
      request<Catalog>("/settings/models", "GET", undefined, signal),
  });
  const search = catalog.data?.search;
  const fresh = () => ({
    key: crypto.randomUUID(),
    name: "",
    id: "",
    base_url: "",
    api: "openai-completions",
    provider: "project",
    thinking_format: null,
    reasoning_efforts: null,
    supported_efforts: [],
  });
  return (
    <section className="platform-page">
      <div className="platform-page-inner flex max-w-4xl flex-col gap-4">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-semibold">
              <EntityIcon kind="model" />
              模型设置
            </h1>
            {catalog.data && catalog.data.models.length > 0 && (
              <p className="mt-2 text-sm text-muted-foreground">
                {catalog.data.revision === "environment"
                  ? "当前使用环境变量或 .env 中的模型。首次保存后，模型列表和默认模型将由管理后台维护。"
                  : "当前使用管理后台保存的模型。修改 .env 中的模型配置不会覆盖此列表。"}
              </p>
            )}
          </div>
          <Button
            disabled={!catalog.data}
            onClick={() => {
              setCreating(true);
              setEditing(fresh());
              setNotice("");
            }}
          >
            <Plus data-icon="inline-start" />
            添加模型
          </Button>
        </div>
        {notice && (
          <Alert>
            <CheckCircle2 />
            <AlertDescription>{notice}</AlertDescription>
          </Alert>
        )}
        {catalog.isPending && (
          <LoadingNotice label="正在读取模型…" className="min-h-16" />
        )}
        {catalog.error && (
          <Alert variant="destructive">
            <AlertDescription>
              {catalog.error.message}
              <Button variant="ghost" onClick={() => void catalog.refetch()}>
                重试
              </Button>
            </AlertDescription>
          </Alert>
        )}
        {catalog.data?.models.length === 0 && (
          <p className="text-sm text-muted-foreground">
            尚未配置模型。点击「添加模型」即可开始配置，无需编辑 .env。
          </p>
        )}
        {catalog.data?.models.map((model) => (
          <Card
            key={model.key}
            className="model-settings-card max-sm:grid-cols-1!"
          >
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <EntityIcon kind="model" />
                {model.name}
                {catalog.data.default === model.key && (
                  <span className="text-xs font-normal text-muted-foreground">
                    默认
                  </span>
                )}
              </CardTitle>
              <CardDescription>
                {catalog.data.providers?.find(
                  (p) => p.key === (model.resolved_provider ?? model.provider),
                )?.name ?? model.api}
                {model.id !== model.name && ` · ${model.id}`}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <p className="text-sm">思考强度 · {describeEfforts(model)}</p>
            </CardContent>
            <CardFooter className="justify-between max-sm:flex-row! max-sm:items-center!">
              <span className="text-xs text-muted-foreground">
                {model.has_key ? "已配置 · 可测试连接" : "待配置密钥"}
              </span>
              <Button
                variant="outline"
                onClick={() => {
                  setCreating(false);
                  setEditing(model);
                  setNotice("");
                }}
                aria-label={`编辑 ${model.name}`}
              >
                <Pencil data-icon="inline-start" />
                编辑
              </Button>
            </CardFooter>
          </Card>
        ))}
        {search && (
          <Card>
            <CardHeader>
              <CardTitle>
                <h2>网页搜索</h2>
              </CardTitle>
              <CardDescription className="wrap-anywhere">
                <span>{search.status}</span>
                {search.enabled && ` · ${search.model}`}
                {" · "}
                <span>
                  {search.revision === "environment" ? "环境配置" : "管理后台"}
                </span>
              </CardDescription>
              <CardAction>
                <Button
                  variant="outline"
                  onClick={() => {
                    setEditingSearch(search);
                    setNotice("");
                  }}
                >
                  配置搜索
                </Button>
              </CardAction>
            </CardHeader>
          </Card>
        )}
        {editingSearch && (
          <SearchEditor
            search={editingSearch}
            onClose={() => setEditingSearch(null)}
            onSaved={async () => {
              await query.invalidateQueries({ queryKey: ["model-settings"] });
              setEditingSearch(null);
              setNotice("搜索设置已保存。");
            }}
          />
        )}
        {!!catalog.data?.runtime?.length && (
          <Card>
            <CardHeader>
              <CardTitle>
                <h2>运行配置</h2>
              </CardTitle>
              <CardDescription>
                当前服务使用的设置及其来源。修改环境变量或 .env 后需重启应用。
              </CardDescription>
            </CardHeader>
            <CardContent>
              <dl className="divide-y text-sm">
                {catalog.data.runtime.map(({ label, value, source }) => (
                  <div
                    key={label}
                    className="grid gap-1 py-2 first:pt-0 last:pb-0 sm:grid-cols-[1fr_2fr_2fr] sm:items-baseline sm:gap-4"
                  >
                    <dt className="font-medium">{label}</dt>
                    <dd className="wrap-anywhere">{value}</dd>
                    <dd className="wrap-anywhere text-xs text-muted-foreground">
                      {source}
                    </dd>
                  </div>
                ))}
              </dl>
            </CardContent>
          </Card>
        )}
        {editing && catalog.data && (
          <ModelEditor
            key={editing.key}
            model={
              creating
                ? editing
                : (catalog.data.models.find(
                    (model) => model.key === editing.key,
                  ) ?? editing)
            }
            creating={creating}
            catalog={catalog.data}
            onClose={() => setEditing(null)}
            onSaved={async () => {
              await Promise.all([
                query.invalidateQueries({ queryKey: ["model-settings"] }),
                query.invalidateQueries({ queryKey: ["model"] }),
              ]);
              setEditing(null);
              setNotice("模型已保存，输入框模型列表已更新。");
            }}
          />
        )}
      </div>
    </section>
  );
}
