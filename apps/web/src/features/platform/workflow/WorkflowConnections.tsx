import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { platformRequest } from "@/lib/platform";
import { ConnectionEditor, type McpServer } from "../../mcp/McpLibrary";
import { useResources, type Choice } from "./ToolAccess";

export type ConnectionTarget = {
  name?: string;
  pick?: (choice: Choice) => void;
};
export function WorkflowConnections({
  target,
  onClose,
}: {
  target: ConnectionTarget;
  onClose: () => void;
}) {
  const cache = useQueryClient();
  const { options, resources, error: discovery } = useResources();
  const servers = useQuery({
    queryKey: ["mcps"],
    queryFn: ({ signal }) =>
      platformRequest<McpServer[]>("/mcp", "GET", undefined, signal),
  });
  const [edit, open] = useState<true | McpServer>();
  const [focus, select] = useState(target.name);
  const [busy, testing] = useState<string>();
  const [error, tell] = useState("");
  async function probe(item: McpServer) {
    open(undefined);
    select(item.name);
    tell("");
    testing(item.name);
    try {
      await platformRequest("/mcp/" + item.id + "/probe", "POST", {
        id: item.id,
      });
    } catch (e) {
      tell((e as Error).message);
    } finally {
      await Promise.all(
        ["mcps", "workflow-tools", "workflow-resources", "workflow-access"].map(
          async (key) => {
            await cache.cancelQueries({ queryKey: [key] });
            await cache.invalidateQueries({ queryKey: [key] });
          },
        ),
      );
      testing(undefined);
    }
  }
  const empty = servers.data?.length === 0 && !busy && !error;
  if (edit || empty)
    return (
      <ConnectionEditor
        workflow
        item={edit === true ? undefined : edit}
        onClose={() => (empty ? onClose() : open(undefined))}
        onSaved={(item) => void probe(item)}
      />
    );
  const items = [...(servers.data ?? [])].sort(
    (a, b) => Number(b.name === focus) - Number(a.name === focus),
  );
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value && !busy) onClose();
      }}
    >
      <DialogContent className="max-h-[90dvh] overflow-y-auto [overflow-wrap:anywhere]">
        <DialogHeader>
          <DialogTitle>工作流 MCP 连接</DialogTitle>
          <DialogDescription>
            检测只读取工具目录。连接或目录改变后，请重新核对工具和版本授权。
          </DialogDescription>
        </DialogHeader>
        {servers.isLoading && <p>正在读取个人连接…</p>}
        {busy && <p role="status">正在检测 {busy}…</p>}
        {(error || servers.error || discovery) && (
          <p role="alert" className="text-sm text-destructive">
            {error || servers.error?.message || discovery}
          </p>
        )}
        {items.map((item) => {
          const tools = options.filter((t) => t.connection === item.name);
          const count = item.probe?.tools.length ?? 0;
          return (
            <section
              key={item.id}
              className="space-y-2 rounded-lg border p-3 text-sm"
            >
              <div className="flex flex-wrap items-center gap-2">
                <strong className="mr-auto">{item.name}</strong>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!!busy}
                  onClick={() => open(item)}
                >
                  编辑
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={!!busy}
                  onClick={() => void probe(item)}
                >
                  {item.probe ? "重新检测" : "检测连接"}
                </Button>
              </div>
              {!item.probe ? (
                <p>尚未检测</p>
              ) : !item.probe.ok ? (
                <p role="alert" className="text-destructive">
                  {item.probe.error || "检测失败，请检查连接。"}
                </p>
              ) : (
                <>
                  <p className="text-xs text-muted-foreground">
                    检测到 {count} 个工具，{tools.length} 个可用于流程。
                    {count > tools.length &&
                      "仅支持参数符合要求的文本、整数和布尔工具。"}
                  </p>
                  {tools.map((t) => (
                    <button
                      type="button"
                      className="block w-full rounded-md bg-muted/60 p-2 text-left hover:bg-muted"
                      key={t.key}
                      disabled={!!busy}
                      onClick={() => {
                        target.pick?.(t);
                        onClose();
                      }}
                    >
                      <span className="float-right text-xs text-primary">
                        {target.pick ? "选择" : "完成"}
                      </span>
                      <code>{t.name}</code>
                      <span className="block line-clamp-2 text-xs text-muted-foreground">
                        {resources?.tools?.[t.key]?.description}
                      </span>
                    </button>
                  ))}
                </>
              )}
            </section>
          );
        })}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" disabled={!!busy} onClick={onClose}>
            返回画布
          </Button>
          <Button disabled={!!busy} onClick={() => open(true)}>
            添加 MCP 连接
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
