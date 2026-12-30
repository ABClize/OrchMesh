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
import { EmergencyStop, stoppingNotice } from "./EmergencyStop";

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
  pinned = false,
  previousGrant,
}: {
  agent: Pick<PublishedAgent, "id" | "name" | "published_version">;
  pinned?: boolean;
  previousGrant?: string;
  onGranted?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [emergencyGrant, setEmergencyGrant] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const { busy, error, action } = useCatalogAction();
  const path = `/agents/${agent.id}/mcp-access`;
  const query = useQuery({
    queryKey: [
      "agents",
      "mcp-access",
      agent.id,
      agent.published_version,
      pinned,
    ],
    queryFn: () =>
      platformRequest<Access>(
        pinned
          ? path + "?version_id=" + encodeURIComponent(agent.published_version)
          : path,
      ),
    enabled: (open || pinned) && !previousGrant,
    staleTime: 0,
  });
  const access: Access | undefined = previousGrant
    ? {
        version_id: agent.published_version,
        grant_id: previousGrant,
        granted: true,
        confirmation: null,
        connections: [],
      }
    : query.data;
  const pending = busy || query.isFetching;
  const emergency = !!access?.grant_id && access.grant_id === emergencyGrant;
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        setEmergencyGrant(null);
        setNotice("");
        setOpen(next);
      }}
    >
      {pinned &&
        !previousGrant &&
        (access && access.version_id === agent.published_version ? (
          <div className="text-xs">
            <strong>MCP · {access.granted ? "已授权" : "未授权"}</strong>
            {access.connections.map((c) => (
              <p key={c.name}>
                {c.name} ·{" "}
                {c.tools.length ? c.tools.join("、") : "请检查个人连接"}
              </p>
            ))}
            {!access.connections.length && (
              <p>发布版本的连接已变化，请联系作者。</p>
            )}
          </div>
        ) : (
          <p>{query.error ? "暂时无法确认授权" : "正在核对 MCP 授权…"}</p>
        ))}
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          {previousGrant ? "管理旧版授权" : "管理 MCP 授权"}
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{agent.name} 的 MCP 授权</DialogTitle>
          <DialogDescription>
            {previousGrant
              ? "旧任务可能仍在使用此版本。你可以撤销这份授权，其他版本的授权将保留。"
              : "授权后，此版本可在获准的任务中用你的账号调用下列工具。结果可能交给委派方或工作流。其他版本需要单独授权。"}
          </DialogDescription>
        </DialogHeader>
        {query.error && !previousGrant ? (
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
            {!previousGrant && !access.connections.length && (
              <p>发布方的连接已变化，请等待作者更新版本。</p>
            )}
            {access.grant_id && (
              <>
                <p className="text-sm text-muted-foreground">
                  撤销后，正在处理的任务也会失去后续访问权限。
                </p>
                <EmergencyStop
                  scope="你本人使用此授权的活动任务"
                  checked={emergency}
                  disabled={pending}
                  onChange={(checked) =>
                    setEmergencyGrant(checked ? access.grant_id : null)
                  }
                />
              </>
            )}
            {notice && (
              <p role="status" className="text-sm">
                {notice}
              </p>
            )}
            <DialogFooter>
              {access.grant_id && (
                <Button
                  variant={emergency ? "destructive" : "outline"}
                  disabled={pending}
                  onClick={() =>
                    void action(async () => {
                      const result = await platformRequest<{
                        stopping: number;
                      }>(
                        `${path}?grant_id=${access.grant_id}${emergency ? "&emergency=true" : ""}`,
                        "DELETE",
                      );
                      if (previousGrant) setOpen(false);
                      setEmergencyGrant(null);
                      if (emergency) setNotice(stoppingNotice(result.stopping));
                    })
                  }
                >
                  {emergency ? "撤销授权并停止任务" : "撤销授权"}
                </Button>
              )}
              {access.confirmation && !emergency && (
                <Button
                  disabled={pending}
                  onClick={() =>
                    void action(async () => {
                      setNotice("");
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
