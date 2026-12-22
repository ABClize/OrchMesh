import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import { agentToolLabels } from "./agentTools";
import { McpAccess } from "./McpAccess";
import type { PublishedAgent } from "./catalog";

export function AgentUpgrade({
  conversationId,
  version,
  published,
  loading,
  failed,
  onStart,
}: {
  conversationId: string;
  version: string | null;
  published?: PublishedAgent;
  loading: boolean;
  failed: boolean;
  onStart: (agent: PublishedAgent) => void;
}) {
  const query = useQueryClient();
  const refresh = () =>
    query.invalidateQueries({ queryKey: ["agents", "market"] });
  const upgrade = useMutation({
    mutationFn: (next: string) =>
      platformRequest(`/conversations/${conversationId}/upgrade`, "POST", {
        expected_published_version: next,
      }),
    onSuccess: async () => {
      await Promise.all([
        query.invalidateQueries({ queryKey: ["conversations"] }),
        query.invalidateQueries({ queryKey: ["capabilities", conversationId] }),
      ]);
    },
    onError: refresh,
  });
  if (loading)
    return (
      <p role="status" className="p-3 text-sm">
        正在检查智能体版本…
      </p>
    );
  if (failed || !published)
    return (
      <Alert className="mx-auto mt-3 max-w-3xl">
        <AlertDescription>
          {failed
            ? "无法确认智能体版本。"
            : "智能体已下架，暂时无法开始新任务。已有任务和对话记录仍可查看。"}
        </AlertDescription>
        <Button size="sm" variant="outline" onClick={() => void refresh()}>
          重新检查
        </Button>
      </Alert>
    );
  const labels = agentToolLabels(published.tools, published.mcp_count);
  return (
    <Alert className="mx-auto mt-3 max-w-3xl gap-2">
      <AlertTitle>
        {published.name} · {version?.slice(0, 8) ?? "未确认"} →{" "}
        {published.published_version.slice(0, 8)}
      </AlertTitle>
      <AlertDescription>
        {labels.length ? "新版能力包括" + labels.join("、") + "。" : null}
        继续此对话会让新版使用已有的对话历史和文件。空白对话不继承这些内容，也不读写个人记忆。
      </AlertDescription>
      {upgrade.error && (
        <p className="text-destructive">{upgrade.error.message}</p>
      )}
      <div className="flex flex-wrap gap-2">
        {published.requires_mcp && <McpAccess agent={published} />}
        <Button
          size="sm"
          variant="outline"
          disabled={upgrade.isPending}
          onClick={() => onStart(published)}
        >
          新建空白对话
        </Button>
        <Button
          size="sm"
          disabled={upgrade.isPending}
          onClick={() => upgrade.mutate(published.published_version)}
        >
          {upgrade.isPending ? "正在升级…" : "同意新版沿用历史和文件"}
        </Button>
      </div>
    </Alert>
  );
}
