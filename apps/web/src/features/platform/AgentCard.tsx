import { McpAccess } from "./McpAccess";
import {
  MessageSquare,
  MoreHorizontal,
  Pencil,
  Play,
  Upload,
  ArrowUpRight,
} from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu";
import type { Agent, PublishedAgent } from "./catalog";
import { agentToolLabels } from "./agentTools";
export function AgentCard({
  agent,
  onTrial,
  onUnpublish,
  busy,
  onStart,
  onEdit,
  onPublish,
  onComments,
  onDelete,
}: {
  agent: Agent | PublishedAgent;
  busy: boolean;
  onStart: () => void;
  onTrial: (agent: Agent) => void;
  onEdit: (agent: Agent) => void;
  onPublish: (agent: Agent) => void;
  onUnpublish: (agent: Agent) => void;
  onComments: () => void;
  onDelete: (agent: Agent) => void;
}) {
  const mine = "draft" in agent;
  const labels = mine
    ? agentToolLabels(agent.draft.tools, agent.draft.mcps?.length)
    : agentToolLabels(agent.tools, agent.mcp_count);
  const published = !!agent.published_version;
  const changed = mine && published && agent.has_unpublished_changes;
  const invalidDraft = mine && !!agent.draft_error;
  const identifier = `${agent.name} · ${agent.id.slice(0, 8)}`;
  return (
    <Card className="agent-library-card">
      <CardHeader>
        <div className="flex items-center justify-between gap-3">
          <div className="agent-library-icon">
            <EntityIcon kind="agent" />
          </div>
          <div className="min-w-0 flex-1">
            <CardTitle className="break-words text-base leading-6">
              {agent.name}
            </CardTitle>
            <p className="text-xs text-muted-foreground" title={agent.id}>
              编号 {agent.id.slice(0, 8)}
            </p>
          </div>
          <Badge
            variant={changed ? "warning" : published ? "success" : "secondary"}
          >
            {changed ? "有未发布修改" : published ? "已发布" : "草稿"}
          </Badge>
        </div>
        <CardDescription
          className="line-clamp-2 min-h-10 break-words leading-5"
          title={agent.description}
        >
          {agent.description || "尚未添加简介"}
        </CardDescription>
      </CardHeader>
      <CardContent className="mt-auto flex flex-col gap-2">
        <p className="truncate text-xs text-muted-foreground">
          {labels.join(" · ") || "专注对话"}
        </p>
        {!mine && (
          <p className="text-xs text-muted-foreground">
            版本 {agent.published_version.slice(0, 8)}
            {agent.shareable && " · 允许任务复用"}
          </p>
        )}
        {changed && (
          <p className="text-xs text-muted-foreground">
            这里显示当前草稿，已发布版本保持不变。
          </p>
        )}
        {invalidDraft && (
          <p
            className="text-xs text-destructive"
            title={agent.draft_error ?? undefined}
          >
            草稿有问题，请编辑后再试运行。
          </p>
        )}
      </CardContent>
      <CardFooter className="flex-col items-stretch gap-2">
        {!mine && agent.requires_mcp && <McpAccess agent={agent} />}
        {mine ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={() => onEdit(agent)}
              >
                <Pencil data-icon="inline-start" />
                编辑
              </Button>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant={changed || !published ? "secondary" : "outline"}
                  disabled={busy || invalidDraft}
                  onClick={() => onTrial(agent)}
                >
                  <Play data-icon="inline-start" />
                  试运行草稿
                </Button>
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      disabled={busy}
                      aria-label={`${identifier} 的更多操作`}
                    >
                      <MoreHorizontal />
                    </Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    <DropdownMenuGroup>
                      <DropdownMenuItem
                        disabled={invalidDraft || (published && !changed)}
                        onSelect={() => onPublish(agent)}
                      >
                        <Upload data-icon="inline-start" />
                        {published ? "发布新版本" : "发布智能体"}
                      </DropdownMenuItem>
                      {published && (
                        <DropdownMenuItem onSelect={() => onUnpublish(agent)}>
                          下架智能体
                        </DropdownMenuItem>
                      )}
                      <DropdownMenuItem
                        variant="destructive"
                        onSelect={() => onDelete(agent)}
                      >
                        删除智能体
                      </DropdownMenuItem>
                    </DropdownMenuGroup>
                  </DropdownMenuContent>
                </DropdownMenu>
              </div>
            </div>
            {published && (
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={onStart}
              >
                开始对话
                <ArrowUpRight data-icon="inline-end" />
              </Button>
            )}
          </>
        ) : (
          <div className="flex items-center justify-between gap-2">
            <Button
              variant="ghost"
              size="sm"
              onClick={onComments}
              aria-label={`查看 ${identifier} 的评论`}
            >
              <MessageSquare data-icon="inline-start" />
              评论
            </Button>
            <Button
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={onStart}
            >
              开始对话
              <ArrowUpRight data-icon="inline-end" />
            </Button>
          </div>
        )}
      </CardFooter>
    </Card>
  );
}
