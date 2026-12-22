import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { platformRequest } from "@/lib/platform";
import { useCatalogAction, type PublishedAgent } from "./catalog";

type Access = {
  version_id: string;
  connections: { name: string; tools: string[] }[];
  confirmation: string | null;
  granted: boolean;
  grant_id: string | null;
};

export function McpAccess({
  agent,
  onGranted,
}: {
  agent: PublishedAgent;
  onGranted?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const { busy, error, action } = useCatalogAction();
  const path = `/agents/${agent.id}/mcp-access`;
  const query = useQuery({
    queryKey: ["agents", "mcp-access", agent.id, agent.published_version],
    queryFn: () => platformRequest<Access>(path),
    enabled: open,
    staleTime: 0,
  });
  const access = query.data;
  const pending = busy || query.isFetching;
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          管理 MCP 授权
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{agent.name} 的 MCP 授权</DialogTitle>
          <DialogDescription>
            授权后，此版本可在对话和委派任务中用你的账号调用下列工具。工具结果可能交给委派方。请只授权可信的智能体。
          </DialogDescription>
        </DialogHeader>
        {query.error ? (
          <p role="alert">{query.error.message}</p>
        ) : !access ? (
          <p>正在核对连接…</p>
        ) : access.version_id !== agent.published_version ? (
          <p role="alert">版本已更新，请刷新智能体列表。</p>
        ) : (
          <>
            <p className="text-sm" role="status">
              版本 {access.version_id.slice(0, 8)} ·{" "}
              {access.granted ? "已授权" : "未授权"}
            </p>
            {access.connections.map(({ name, tools }) => (
              <p className="rounded-md border p-3 text-sm" key={name}>
                <strong>{name}</strong>{" "}
                {tools.length
                  ? tools.join("、")
                  : "找不到匹配的个人连接。请在 MCP 页面检查名称、服务地址、传输和加载方式，再测试工具目录。"}
              </p>
            ))}
            {!access.connections.length && (
              <p>发布方的连接已变化，请等待作者更新版本。</p>
            )}
            {access.grant_id && (
              <p className="text-sm text-muted-foreground">
                撤销后，正在处理的任务也会失去后续访问权限。已发送的请求和已交付的内容无法撤回。
              </p>
            )}
            <DialogFooter>
              {access.grant_id && (
                <Button
                  variant="outline"
                  disabled={pending}
                  onClick={() =>
                    void action(() =>
                      platformRequest(
                        `${path}?grant_id=${access.grant_id}`,
                        "DELETE",
                      ),
                    )
                  }
                >
                  撤销授权
                </Button>
              )}
              {access.confirmation && (
                <Button
                  disabled={pending}
                  onClick={() =>
                    void action(async () => {
                      await platformRequest(path, "PUT", {
                        version_id: access.version_id,
                        confirmation: access.confirmation,
                      });
                      onGranted?.();
                    })
                  }
                >
                  授权此版本
                </Button>
              )}
            </DialogFooter>
          </>
        )}
        {error && <p role="alert">{error}</p>}
      </DialogContent>
    </Dialog>
  );
}
