import { skillTitle, skillDescription } from "@/features/skills/catalog";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetDescription,
} from "@/components/ui/sheet";
import { requestNavigation } from "@/lib/unsavedChanges";
import { platformRequest } from "@/lib/platform";
import { SkillVersionPreview } from "@/features/skills/SkillVersionPreview";
import { AgentEditor } from "../AgentEditor";
import type { Agent } from "../catalog";
import type { GraphNode } from "./types";
import { useResources } from "./ToolAccess";

const modeLabel = {
  automatic: "可自动使用",
  manual: "仅限手动触发",
  unavailable: "当前不可用",
};
type Tab = "skills" | "mcp";
function AuthorDraft({
  id,
  tab,
  close,
  saved,
}: {
  id: string;
  tab: Tab;
  close: () => void;
  saved: () => void;
}) {
  const [busy, block] = useState(false);
  const { resources } = useResources();
  const revisions = [
    ...(resources?.skills ?? []),
    ...(resources?.agents
      .filter((a) => a.agent_id === id)
      .flatMap((a) => a.skills) ?? []),
  ];
  const modes = new Map(revisions.map((s) => [s.revision, modeLabel[s.mode]]));
  const agent = useQuery({
    queryKey: ["agents", "draft", id],
    queryFn: ({ signal }) =>
      platformRequest<Agent>(
        "/agents/" + encodeURIComponent(id),
        "GET",
        undefined,
        signal,
      ),
  });
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open && !busy) requestNavigation(close);
      }}
    >
      <SheetContent
        showCloseButton={!agent.data}
        className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-3xl"
      >
        {agent.data ? (
          <AgentEditor
            agent={agent.data}
            initialTab={tab}
            skillUsage={(revision) =>
              modes.get(revision) ?? "请查看此版本的使用限制"
            }
            presentation="sheet"
            onBusyChange={block}
            onClose={close}
            onSaved={saved}
          />
        ) : (
          <div className="p-6">
            <SheetTitle>助手草稿</SheetTitle>
            <SheetDescription>
              {agent.error?.message ?? "正在读取…"}
            </SheetDescription>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}

export function AgentCapabilities({
  binding,
  compact,
}: {
  binding: NonNullable<GraphNode["binding"]>;
  compact?: boolean;
}) {
  const { resources } = useResources();
  const [editing, open] = useState<Tab>();
  const [saved, tell] = useState(false);
  const [preview, view] = useState<{ id: string; revision: string }>();
  const pinned = resources?.agents?.find(
    (a) =>
      a.agent_id === binding.agent_id && a.version_id === binding.version_id,
  );
  if (!pinned)
    return !compact && resources ? (
      <p>仅作者可查看此版本的技能绑定。请向作者确认所需能力。</p>
    ) : null;
  const automatic = pinned.skills.filter((s) => s.mode === "automatic").length;
  if (compact)
    return pinned.skills.length ||
      Object.keys(pinned.connections ?? {}).length ? (
      <small>
        {pinned.skills.length > 0 && (
          <>
            可自动使用 {automatic} / {pinned.skills.length} 项技能{" "}
          </>
        )}
        {Object.keys(pinned.connections ?? {}).map((name) => (
          <span className="block truncate" key={name}>
            MCP · {name}
          </span>
        ))}
      </small>
    ) : null;
  return (
    <>
      <h3>技能 · 可自动使用 {automatic} 项</h3>
      {pinned.skills.map((s) => {
        const current = resources?.skills.find((v) => v.id === s.id);
        return (
          <div
            key={s.id}
            className="space-y-1 rounded-lg border p-2 text-xs [overflow-wrap:anywhere]"
          >
            <div className="flex flex-wrap justify-between gap-1">
              <strong title={s.name}>{skillTitle(s)}</strong>
              <span
                className={
                  s.mode === "automatic"
                    ? "text-primary"
                    : "text-muted-foreground"
                }
              >
                {modeLabel[s.mode]}
              </span>
            </div>
            <p>{skillDescription(s)}</p>
            <Button
              size="xs"
              variant="link"
              className="px-0"
              disabled={!current}
              onClick={() => view({ id: s.id, revision: s.revision })}
            >
              查看内容 · {s.revision.slice(0, 8)}
              {current && current.revision !== s.revision && " · 有新版"}
            </Button>
            {s.mode === "manual" && <p>工作流委派不能手动触发此技能。</p>}
          </div>
        );
      })}
      {Object.entries(pinned.connections).map(([name, tools]) => (
        <div className="text-xs [overflow-wrap:anywhere]" key={name}>
          <strong>MCP · {name}</strong>
          <p>
            {tools
              ? "可按需调用 · " + tools.join("、")
              : "绑定的连接或目录已变更，请重新配置并发布助手。"}
          </p>
        </div>
      ))}
      <div className="flex flex-wrap gap-1">
        <Button size="xs" variant="outline" onClick={() => open("skills")}>
          编辑助手技能
        </Button>
        <Button size="xs" variant="outline" onClick={() => open("mcp")}>
          编辑助手 MCP
        </Button>
      </div>
      <p>
        {saved && "助手草稿已保存。"}
        请在智能体库试跑并发布，再回到此节点选择新版本。
      </p>
      {preview && (
        <SkillVersionPreview {...preview} onClose={() => view(undefined)} />
      )}
      {editing && (
        <AuthorDraft
          id={binding.agent_id}
          tab={editing}
          close={() => open(undefined)}
          saved={() => tell(true)}
        />
      )}
    </>
  );
}
