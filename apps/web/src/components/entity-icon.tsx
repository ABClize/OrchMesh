import {
  Bot,
  BookOpen,
  Brain,
  Circle,
  Cpu,
  GitBranch,
  Layers,
  LibraryBig,
  ListOrdered,
  MessageSquare,
  Plug,
  Sparkles,
  UserRound,
  Users,
  Wrench,
  ScrollText,
  type LucideProps,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { isCollaborationTool } from "@/lib/toolLabels";

const icons = {
  agent: Bot,
  user: UserRound,
  users: Users,
  tool: Wrench,
  mcp: Plug,
  turn: Layers,
  step: ListOrdered,
  task: Layers,
  skill: BookOpen,
  knowledge: LibraryBig,
  memory: Brain,
  reasoning: Sparkles,
  model: Cpu,
  delegation: GitBranch,
  message: MessageSquare,
  event: Circle,
  prompt: ScrollText,
};

export type EntityKind = keyof typeof icons;
const toolKinds: Readonly<Record<string, EntityKind>> = {
  skill: "skill",
  inspect_skill: "skill",
  find_skill: "skill",
  list_skills: "skill",
  list_mcp_servers: "mcp",
  import_skill: "skill",
  edit_skill_file: "skill",
  search_knowledge: "knowledge",
  remember_preference: "memory",
  list_agent_drafts: "agent",
  save_agent_draft: "agent",
};
/** Trace classification is separate from the shared tool icon color. */
export const toolEntityKind = (name: string): EntityKind =>
  isCollaborationTool(name)
    ? "delegation"
    : Object.hasOwn(toolKinds, name)
      ? toolKinds[name]
      : "tool";
export const entityColor = (kind: EntityKind) =>
  `var(--entity-${kind === "prompt" ? "neutral" : kind})`;

type EntityIconProps = Omit<LucideProps, "color"> & {
  kind: EntityKind;
  icon?: typeof Wrench;
};

/** Category is stable across views; execution status is rendered separately. */
export function EntityIcon({
  kind,
  className,
  style,
  size = 16,
  icon,
  ...props
}: EntityIconProps) {
  const Icon = icon ?? icons[kind];
  return (
    <Icon
      aria-hidden="true"
      {...props}
      size={size}
      strokeWidth={2}
      className={cn("entity-icon shrink-0", className)}
      data-entity-kind={kind}
      style={{ ...style, color: entityColor(kind) }}
    />
  );
}

export function ToolIcon({
  name,
  ...props
}: Omit<EntityIconProps, "kind" | "icon"> & { name: string }) {
  return <EntityIcon {...props} kind="tool" data-tool-name={name} />;
}
