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
import type { Agent } from "./catalog";
import { agentToolNames } from "./agentTools";
export function AgentCard({
  agent,
  mine,
  busy,
  onStart,
  onEdit,
  onPublish,
  onComments,
  onDelete,
}: {
  agent: Agent;
  mine: boolean;
  busy: boolean;
  onStart: (draft: boolean) => void;
  onEdit: () => void;
  onPublish: () => void;
  onComments: () => void;
  onDelete: () => void;
}) {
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
          <Badge
            variant={changed ? "warning" : published ? "success" : "secondary"}
          >
            {changed ? "有未发布修改" : published ? "已发布" : "草稿"}
          </Badge>
        </div>
        <CardTitle className="min-w-0 break-words text-base leading-6">
          {agent.name}
        </CardTitle>
        <p className="text-xs text-muted-foreground" title={agent.id}>
          编号 {agent.id.slice(0, 8)}
        </p>
        <CardDescription
          className="line-clamp-2 min-h-10 break-words leading-5"
          title={agent.description}
        >
          {agent.description || "尚未添加简介"}
        </CardDescription>
      </CardHeader>
      <CardContent className="mt-auto flex flex-col gap-2">
        <p className="truncate text-xs text-muted-foreground">
          {(agent.draft.tools ?? [])
            .map((t) => agentToolNames[t] ?? t)
            .join(" · ") || "专注对话"}
        </p>
        {!!agent.draft.mcps?.length && (
          <p className="text-xs text-muted-foreground">
            已配置 {agent.draft.mcps.length} 个 MCP
          </p>
        )}
        {changed && (
          <p className="text-xs text-muted-foreground">
            这里显示当前草稿；已发布版本尚未更新。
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
        {mine ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                onClick={onEdit}
              >
                <Pencil data-icon="inline-start" />
                编辑
              </Button>
              <div className="flex items-center gap-1">
                <Button
                  size="sm"
                  variant={changed || !published ? "secondary" : "outline"}
                  disabled={busy || invalidDraft}
                  onClick={() => onStart(true)}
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
                        onSelect={onPublish}
                      >
                        <Upload data-icon="inline-start" />
                        {published ? "发布新版本" : "发布智能体"}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        variant="destructive"
                        onSelect={onDelete}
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
                onClick={() => onStart(false)}
              >
                使用已发布版本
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
              onClick={() => onStart(false)}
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
