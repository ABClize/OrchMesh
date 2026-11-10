import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Pencil, CheckCircle2 } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardHeader,
  CardTitle,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { LoadingNotice } from "@/components/loading-notice";
import { platformRequest as request } from "@/lib/platform";
import { ModelEditor } from "./ModelEditor";
import { effortNames, type Profile, type Catalog } from "./types";

function describeEfforts(profile: Profile) {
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
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState("");
  const catalog = useQuery({
    queryKey: ["model-settings"],
    queryFn: ({ signal }) =>
      request<Catalog>("/settings/models", "GET", undefined, signal),
  });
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
            <p className="mt-2 text-sm text-muted-foreground">
              添加模型后，即可在对话输入框中切换。
            </p>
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
            尚未配置模型，添加后即可开始对话。
          </p>
        )}
        {catalog.data?.models.map((model) => (
          <Card key={model.key} className="model-settings-card">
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
            </CardHeader>
            <CardContent>
              <p className="mt-2 text-sm">思考：{describeEfforts(model)}</p>
            </CardContent>
            <CardFooter className="justify-between">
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
