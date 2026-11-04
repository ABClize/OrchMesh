import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Plug, Plus, MoreHorizontal } from "lucide-react";
import { platformRequest } from "@/lib/platform";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  Field,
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
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu";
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

export type McpServer = {
  id: string;
  name: string;
  url: string;
  transport: "streamable-http" | "sse";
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
  token: string;
  headers: string;
  clear: boolean;
  hasCredentials: boolean;
};
function form(item?: McpServer): Editor {
  return {
    id: item?.id,
    name: item?.name ?? "",
    url: item?.url ?? "",
    transport: item?.transport ?? "streamable-http",
    token: "",
    headers: "",
    clear: false,
    hasCredentials: item?.has_credentials ?? false,
  };
}
export function McpLibrary() {
  const query = useQueryClient();
  const list = useQuery({
    queryKey: ["mcps"],
    queryFn: ({ signal }) =>
      platformRequest<McpServer[]>("/mcp", "GET", undefined, signal),
  });
  const [editor, setEditor] = useState<Editor | null>(null);
  const [original, setOriginal] = useState("");
  const [deleting, setDeleting] = useState<McpServer | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const dirty = !!editor && JSON.stringify(editor) !== original;
  useUnsavedChanges(dirty);
  function edit(item?: McpServer) {
    const value = form(item);
    setEditor(value);
    setOriginal(JSON.stringify(value));
    setError("");
  }
  async function action(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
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
    <section className="h-full overflow-y-auto p-6">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <header className="flex items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-medium">
              <Plug />
              MCP
            </h1>
            <p className="mt-2 text-sm text-muted-foreground">
              添加你的工具服务地址，启用后会在对话中自动加载。连接仅供本人使用。
            </p>
          </div>
          <Button onClick={() => edit()}>
            <Plus data-icon="inline-start" />
            添加 MCP
          </Button>
        </header>
        {!editor && failure()}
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
          <p className="text-sm text-muted-foreground">
            还没有 MCP 连接。添加服务地址即可使用。
          </p>
        ) : (
          <div className="grid gap-4 sm:grid-cols-2">
            {list.data.map((item) => (
              <Card key={item.id}>
                <CardHeader>
                  <CardTitle className="flex flex-wrap items-center gap-2">
                    {item.name}
                    <Badge variant="outline">
                      {item.enabled ? "已启用" : "已停用"}
                    </Badge>
                    <Badge variant="secondary">
                      {item.transport === "sse" ? "SSE" : "Streamable HTTP"}
                    </Badge>
                  </CardTitle>
                  <CardDescription className="break-all">
                    {displayUrl(item.url)}
                  </CardDescription>
                </CardHeader>
                <CardContent className="flex flex-col gap-3">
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
                      variant="ghost"
                      disabled={busy}
                      onClick={() => edit(item)}
                    >
                      编辑
                    </Button>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`${item.name} 的更多操作`}
                          disabled={busy}
                        >
                          <MoreHorizontal />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent>
                        <DropdownMenuGroup>
                          <DropdownMenuItem
                            onSelect={() =>
                              void action(() =>
                                platformRequest(
                                  `/mcp/${item.id}/state`,
                                  "PUT",
                                  { id: item.id, enabled: !item.enabled },
                                ),
                              )
                            }
                          >
                            {item.enabled ? "停用" : "启用"}
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            variant="destructive"
                            onSelect={() => setDeleting(item)}
                          >
                            删除连接
                          </DropdownMenuItem>
                        </DropdownMenuGroup>
                      </DropdownMenuContent>
                    </DropdownMenu>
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
        <Dialog
          open={!!editor}
          onOpenChange={(open) => {
            if (!open && !busy) requestNavigation(() => setEditor(null));
          }}
        >
          <DialogContent className="max-h-[90dvh] overflow-y-auto">
            <DialogHeader>
              <DialogTitle>{editor?.id ? "编辑 MCP" : "添加 MCP"}</DialogTitle>
              <DialogDescription>
                选择服务提供的传输方式，保存后自动加载。
              </DialogDescription>
            </DialogHeader>
            {editor && (
              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => {
                  e.preventDefault();
                  void action(async () => {
                    const headers = parseHeaders(editor.headers);
                    const payload = {
                      url: editor.url,
                      transport: editor.transport,
                      ...(editor.name ? { name: editor.name } : {}),
                      ...(editor.token ? { token: editor.token } : {}),
                      ...(headers ? { headers } : {}),
                      clear_credentials: editor.clear,
                    };
                    await platformRequest(
                      editor.id ? `/mcp/${editor.id}` : "/mcp",
                      editor.id ? "PUT" : "POST",
                      payload,
                    );
                    setEditor(null);
                  });
                }}
              >
                <FieldGroup className="gap-4">
                  <Field>
                    <FieldLabel htmlFor="mcp-name">名称（可选）</FieldLabel>
                    <Input
                      id="mcp-name"
                      value={editor.name}
                      placeholder="留空自动命名"
                      pattern="[a-z][a-z0-9-]{0,31}"
                      maxLength={32}
                      title="以小写字母开头，可包含数字和短横线，最多 32 个字符"
                      disabled={busy}
                      onChange={(e) =>
                        setEditor({ ...editor, name: e.target.value })
                      }
                    />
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
                      onChange={(e) =>
                        setEditor({ ...editor, url: e.target.value })
                      }
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="mcp-token">
                      访问令牌（可选）
                    </FieldLabel>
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
                      鉴权信息已保存，留空保持原样。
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
                {failure()}
                <div className="flex justify-end gap-2">
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => requestNavigation(() => setEditor(null))}
                  >
                    取消
                  </Button>
                  <Button disabled={busy}>{busy ? "正在保存…" : "保存"}</Button>
                </div>
              </form>
            )}
          </DialogContent>
        </Dialog>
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
                {deleting?.name} 将从你的连接中移除。
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={busy}>取消</AlertDialogCancel>
              <AlertDialogAction
                disabled={busy}
                onClick={(e) => {
                  e.preventDefault();
                  if (deleting)
                    void action(async () => {
                      await platformRequest(`/mcp/${deleting.id}`, "DELETE");
                      setDeleting(null);
                    });
                }}
              >
                删除连接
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
