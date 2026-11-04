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
  list_skills: "skill",
  import_skill: "skill",
  edit_skill_file: "skill",
  search_knowledge: "knowledge",
  remember_preference: "memory",
  start_agent_task: "delegation",
  list_agent_drafts: "agent",
  save_agent_draft: "agent",
};
/** Resource categories retain their color; all calls use the same ToolIcon. */
export const toolEntityKind = (name: string): EntityKind =>
  Object.hasOwn(toolKinds, name) ? toolKinds[name] : "tool";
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
  return <EntityIcon {...props} kind={toolEntityKind(name)} icon={Wrench} />;
}
