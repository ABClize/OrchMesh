import { remoteSettings } from "./remoteSettings";
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { PageHeader } from "@/components/page-header";
import { ResourceEmpty } from "@/components/resource-empty";
import { platformRequest } from "@/lib/platform";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import {
  Field,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldTitle,
} from "@/components/ui/field";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogCancel,
  AlertDialogAction,
} from "@/components/ui/alert-dialog";
import { LoadingNotice } from "@/components/loading-notice";
import {
  EmergencyStop,
  stoppingNotice,
} from "@/features/platform/EmergencyStop";

const NAME_RULES =
  "只能使用小写英文字母 a–z、数字 0–9 和短横线（-），以小写英文字母开头，最多 32 个字符。不能使用汉字、大写字母、空格、下划线或其他符号。留空自动命名。";

export type McpServer = {
  id: string;
  name: string;
  url: string;
  transport: "streamable-http" | "sse";
  tool_loading: "eager" | "on-demand";
  enabled: boolean;
  has_credentials: boolean;
  probe: {
    ok: boolean;
    tools: { name: string; description: string }[];
    error?: string;
  } | null;
};
type Editor = {
  id?: string;
  name: string;
  url: string;
  transport: McpServer["transport"];
  loading: McpServer["tool_loading"];
  token: string;
  headers: string;
  clear: boolean;
  hasCredentials: boolean;
  savedUrl?: string;
};
function form(item?: McpServer): Editor {
  return {
    id: item?.id,
    name: item?.name ?? "",
    url: item?.url ?? "",
    transport: item?.transport ?? "streamable-http",
    loading: item?.tool_loading ?? "eager",
    token: "",
    headers: "",
    clear: false,
    hasCredentials: item?.has_credentials ?? false,
    savedUrl: item?.url,
  };
}
export function McpLibrary() {
  const query = useQueryClient();
  const list = useQuery({
    queryKey: ["mcps"],
    queryFn: ({ signal }) =>
      platformRequest<McpServer[]>("/mcp", "GET", undefined, signal),
  });
  const [editor, setEditor] = useState<McpServer | true | null>(null);
  const [deleting, setDeleting] = useState<
    (McpServer & { emergency: boolean }) | null
  >(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  function edit(item?: McpServer) {
    setEditor(item ?? true);
    setError("");
  }
  async function action(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await work();
      await query.invalidateQueries({ queryKey: ["mcps"] });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function failure() {
    return (
      (error || list.error) && (
        <Alert variant="destructive">
          <AlertDescription>{error || list.error?.message}</AlertDescription>
        </Alert>
      )
    );
  }
  return (
    <section className="platform-page h-full">
      <div className="platform-page-inner flex flex-col gap-6">
        <PageHeader
          kind="mcp"
          title="MCP"
          description="在此管理 MCP 连接。「在 OrchMesh 中启用」只控制主智能体，其他智能体在编辑页单独绑定。"
          actions={
            <Button onClick={() => edit()}>
              <Plus data-icon="inline-start" />
              添加 MCP
            </Button>
          }
        />
        {!editor && !deleting && failure()}
        {notice && (
          <p role="status" className="text-sm text-muted-foreground">
            {notice}
          </p>
        )}
        {list.isPending ? (
          <LoadingNotice label="正在读取 MCP…" />
        ) : list.error ? (
          <Button
            className="self-start"
            variant="outline"
            onClick={() => void list.refetch()}
          >
            重新读取
          </Button>
        ) : !list.data?.length ? (
          <ResourceEmpty
            kind="mcp"
            title="还没有 MCP 连接"
            description="添加工具服务地址后，可分别选择在主智能体中启用，或绑定给其他智能体。"
            action={
              <Button variant="outline" onClick={() => edit()}>
                添加连接
              </Button>
            }
          />
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            {list.data.map((item) => (
              <Card key={item.id}>
                <CardHeader>
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <CardTitle className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                      <span className="min-w-0 break-words">{item.name}</span>
                      <Badge variant="secondary">
                        {item.transport === "sse" ? "SSE" : "Streamable HTTP"}
                      </Badge>
                      {item.tool_loading === "on-demand" && (
                        <Badge variant="outline">按需加载</Badge>
                      )}
                    </CardTitle>
                    <Field
                      orientation="horizontal"
                      className="w-auto shrink-0 gap-2"
                    >
                      <FieldLabel htmlFor={`mcp-enabled-${item.id}`}>
                        在 OrchMesh 中启用
                      </FieldLabel>
                      <Switch
                        id={`mcp-enabled-${item.id}`}
                        aria-label={`在 OrchMesh 中启用 ${item.name}`}
                        checked={item.enabled}
                        disabled={busy}
                        onCheckedChange={(enabled) =>
                          void action(() =>
                            platformRequest(`/mcp/${item.id}/state`, "PUT", {
                              id: item.id,
                              enabled,
                            }),
                          )
                        }
                      />
                    </Field>
                  </div>
                  <CardDescription className="break-all">
                    {displayUrl(item.url)}
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-col gap-3">
                  {item.tool_loading === "on-demand" && !item.probe && (
                    <p role="status" className="text-sm text-muted-foreground">
                      点击“测试连接”生成工具目录，之后的新任务就能搜索工具。
                    </p>
                  )}
                  {item.probe && (
                    <p role="status" className="text-sm text-muted-foreground">
                      {item.probe.ok
                        ? `连接正常 · ${item.probe.tools.length} 个工具`
                        : item.probe.error}
                    </p>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() =>
                        void action(() =>
                          platformRequest(`/mcp/${item.id}/probe`, "POST", {
                            id: item.id,
                          }),
                        )
                      }
                    >
                      测试连接
                    </Button>
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => edit(item)}
                    >
                      编辑
                    </Button>
                    <Button
                      variant="destructive"
                      disabled={busy}
                      onClick={() => {
                        setError("");
                        setDeleting({ ...item, emergency: false });
                      }}
                    >
                      <Trash2 data-icon="inline-start" />
                      删除连接
                    </Button>
                  </div>
                  {item.probe?.ok && item.probe.tools.length > 0 && (
                    <details>
                      <summary className="cursor-pointer text-sm">
                        查看工具
                      </summary>
                      <div className="mt-2 flex flex-col gap-3">
                        {item.probe.tools.map((tool) => (
                          <div key={tool.name}>
                            <p className="break-all text-sm">{tool.name}</p>
                            <p className="text-xs text-muted-foreground">
                              {tool.description}
                            </p>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
        )}
        {editor && (
          <ConnectionEditor
            item={editor === true ? undefined : editor}
            onClose={() => setEditor(null)}
            onSaved={() => {
              setEditor(null);
              setNotice("");
              void query
                .cancelQueries({ queryKey: ["mcps"] })
                .then(() => query.invalidateQueries({ queryKey: ["mcps"] }));
            }}
          />
        )}
        <AlertDialog
          open={!!deleting}
          onOpenChange={(open) => {
            if (!open && !busy) setDeleting(null);
          }}
        >
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>删除 MCP 连接？</AlertDialogTitle>
              <AlertDialogDescription>
                {deleting?.name}{" "}
                将从你的连接中移除。绑定此连接的智能体将无法继续使用它，其他使用者也可能受影响。
              </AlertDialogDescription>
            </AlertDialogHeader>
            {deleting && (
              <EmergencyStop
                scope="仅你本人绑定此连接的活动任务"
                checked={deleting.emergency}
                disabled={busy}
                onChange={(emergency) =>
                  setDeleting({ ...deleting, emergency })
                }
              />
            )}
            {failure()}
            <AlertDialogFooter>
              <AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
              <AlertDialogAction
                variant={deleting?.emergency ? "destructive" : "default"}
                disabled={busy}
                onClick={(e) => {
                  e.preventDefault();
                  if (deleting)
                    void action(async () => {
                      const { id, emergency } = deleting;
                      const result = await platformRequest<{
                        stopping: number;
                      }>(
                        `/mcp/${id}${emergency ? "?emergency=true" : ""}`,
                        "DELETE",
                      );
                      if (emergency) setNotice(stoppingNotice(result.stopping));
                      setDeleting(null);
                    });
                }}
              >
                {deleting?.emergency ? "删除连接并停止任务" : "删除连接"}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </section>
  );
}
function displayUrl(value: string) {
  try {
    const url = new URL(value);
    return url.origin + url.pathname;
  } catch {
    return value;
  }
}
function parseHeaders(text: string): Record<string, string> | undefined {
  if (!text.trim()) return undefined;
  try {
    const value: unknown = JSON.parse(text);
    if (
      value &&
      typeof value === "object" &&
      !Array.isArray(value) &&
      Object.values(value).every((v) => typeof v === "string")
    )
      return value as Record<string, string>;
  } catch {
    // Use one actionable validation message for malformed JSON and wrong shapes.
  }
  throw new Error("请求头须为 JSON 对象，且每个值都是字符串");
}

export function ConnectionEditor({
  item,
  workflow,
  onSaved,
  onClose,
}: {
  item?: McpServer;
  workflow?: boolean;
  onSaved: (saved: McpServer) => void;
  onClose: () => void;
}) {
  const [editor, setEditor] = useState(() => form(item));
  const [raw, paste] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dirty = !!raw || JSON.stringify(editor) !== JSON.stringify(form(item));
  useUnsavedChanges(dirty);
  const cancel = () => (dirty ? requestNavigation(onClose) : onClose());
  async function action(work: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) cancel();
      }}
    >
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editor?.id ? "编辑 MCP" : "添加 MCP"}</DialogTitle>
          <DialogDescription>
            {workflow
              ? item
                ? "修改此连接会影响使用它的其他任务和授权。保存后将重新检测。"
                : "保存到个人连接库并检测工具。不会自动启用主智能体或授予流程执行权限。"
              : "保存到连接库。主智能体需要单独启用，其他智能体需要分别绑定。"}
          </DialogDescription>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (raw.trim()) {
              setError("请先将 JSON 填入表单，或清空粘贴框。");
              return;
            }
            void action(async () => {
              const headers = parseHeaders(editor.headers);
              const payload = {
                url: editor.url,
                transport: editor.transport,
                tool_loading: editor.loading,
                ...(editor.name ? { name: editor.name } : {}),
                ...(editor.token ? { token: editor.token } : {}),
                ...(headers ? { headers } : {}),
                clear_credentials: editor.clear,
              };
              const saved = await platformRequest<McpServer>(
                editor.id ? `/mcp/${editor.id}` : "/mcp",
                editor.id ? "PUT" : "POST",
                payload,
              );
              onSaved(saved);
            });
          }}
        >
          {!item && (
            <details className="rounded-md border p-3 text-sm">
              <summary className="cursor-pointer">粘贴远程连接 JSON</summary>
              <p className="mt-2 text-xs text-muted-foreground">
                支持一个 HTTP 或 SSE
                服务。填入会替换下方表单，保存前请核对地址和鉴权。
              </p>
              <Textarea
                className="my-2 font-mono"
                value={raw}
                disabled={busy}
                aria-label="远程连接 JSON"
                autoComplete="off"
                spellCheck={false}
                placeholder={
                  '{"mcpServers":{"warehouse":{"url":"https://example.com/mcp"}}}'
                }
                onChange={(e) => paste(e.target.value)}
              />
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={busy || !raw.trim()}
                onClick={() => {
                  try {
                    setEditor({ ...form(), ...remoteSettings(raw) });
                    paste("");
                    setError("");
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                填入表单
              </Button>
            </details>
          )}
          <FieldGroup className="gap-4">
            <Field>
              <FieldLabel htmlFor="mcp-name">名称（可选）</FieldLabel>
              <Input
                id="mcp-name"
                value={editor.name}
                placeholder="留空自动命名"
                pattern={"[a-z][a-z0-9\\-]{0,31}"}
                maxLength={32}
                title={NAME_RULES}
                aria-describedby="mcp-name-rules"
                autoCapitalize="none"
                spellCheck={false}
                onInvalid={(e) => e.currentTarget.setCustomValidity(NAME_RULES)}
                disabled={busy}
                onChange={(e) => {
                  e.currentTarget.setCustomValidity("");
                  setError("");
                  setEditor({ ...editor, name: e.target.value });
                }}
              />
              <FieldDescription id="mcp-name-rules">
                {NAME_RULES}
                <span className="mt-1 block">
                  例如：<code>amap</code>、<code>amap-tools</code>、
                  <code>tools-2</code>。
                </span>
              </FieldDescription>
            </Field>
            <Field>
              <FieldTitle id="mcp-transport-label">传输方式</FieldTitle>
              <ToggleGroup
                type="single"
                variant="outline"
                aria-labelledby="mcp-transport-label"
                value={editor.transport}
                disabled={busy}
                onValueChange={(value) => {
                  if (value === "sse" || value === "streamable-http")
                    setEditor({ ...editor, transport: value });
                }}
              >
                <ToggleGroupItem value="streamable-http">
                  Streamable HTTP
                </ToggleGroupItem>
                <ToggleGroupItem value="sse">SSE</ToggleGroupItem>
              </ToggleGroup>
            </Field>
            <Field>
              <FieldTitle id="mcp-loading-label">工具加载方式</FieldTitle>
              <ToggleGroup
                type="single"
                variant="outline"
                aria-labelledby="mcp-loading-label"
                aria-describedby="mcp-loading-hint"
                disabled={busy}
                value={editor.loading}
                onValueChange={(value) => {
                  if (value === "eager" || value === "on-demand")
                    setEditor({ ...editor, loading: value });
                }}
              >
                <ToggleGroupItem value="eager">全部加载</ToggleGroupItem>
                <ToggleGroupItem value="on-demand">按需加载</ToggleGroupItem>
              </ToggleGroup>
              <FieldDescription id="mcp-loading-hint">
                {editor.loading === "on-demand"
                  ? "保存后请测试连接。助手按需搜索工具，可能增加一次模型调用。服务的工具有变化时，请重新测试连接。"
                  : "直接提供全部工具和参数，适合工具较少的服务。"}
              </FieldDescription>
            </Field>
            <Field>
              <FieldLabel htmlFor="mcp-url">服务地址</FieldLabel>
              <Input
                id="mcp-url"
                type="url"
                value={editor.url}
                placeholder={
                  editor.transport === "sse"
                    ? "https://example.com/sse"
                    : "https://example.com/mcp"
                }
                required
                disabled={busy}
                onChange={(e) => setEditor({ ...editor, url: e.target.value })}
              />
            </Field>
            <Field>
              <FieldLabel htmlFor="mcp-token">访问令牌（可选）</FieldLabel>
              <Input
                id="mcp-token"
                type="password"
                autoComplete="new-password"
                value={editor.token}
                disabled={busy}
                onChange={(e) =>
                  setEditor({ ...editor, token: e.target.value })
                }
              />
            </Field>
            {editor.hasCredentials && (
              <p className="text-sm text-muted-foreground">
                {editor.url.trim() !== editor.savedUrl
                  ? "新地址不会沿用已保存的鉴权信息。需要鉴权时请重新填写。"
                  : editor.clear
                    ? "保存后会移除原来的鉴权信息。"
                    : "鉴权信息已保存，留空保持原样。"}
              </p>
            )}
            <Field>
              <FieldLabel htmlFor="mcp-headers">
                自定义请求头（可选，JSON）
              </FieldLabel>
              <Textarea
                id="mcp-headers"
                value={editor.headers}
                placeholder={'{"X-API-Key": "..."}'}
                disabled={busy}
                onChange={(e) =>
                  setEditor({ ...editor, headers: e.target.value })
                }
              />
            </Field>
            {editor.hasCredentials && (
              <Field>
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={editor.clear}
                    disabled={busy}
                    onChange={(e) =>
                      setEditor({ ...editor, clear: e.target.checked })
                    }
                  />
                  清除已保存的鉴权
                </label>
              </Field>
            )}
          </FieldGroup>
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              disabled={busy}
              onClick={() => cancel()}
            >
              取消
            </Button>
            <Button disabled={busy}>
              {busy ? "正在保存…" : workflow ? "保存并检测" : "保存"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
