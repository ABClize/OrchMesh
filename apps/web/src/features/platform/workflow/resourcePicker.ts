import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "../catalog";
import type { GraphNode } from "./types";

export type Preset = Pick<GraphNode, "name" | "binding" | "tool">;
type Tool = NonNullable<GraphNode["tool"]>;
type Info = components["schemas"]["WorkflowResources"];
export const agentPreset = (agent: PublishedAgent): Preset => ({
  name: agent.name.slice(0, 100),
  binding: { agent_id: agent.id, version_id: agent.published_version },
});
export const toolPreset = (tool: Tool): Preset => ({
  name: tool.name.slice(0, 100),
  tool,
});

// Resolve drop data against the current, user-scoped lists. A drag can originate
// outside the app. Never accept a graph or a binding from the data transfer.
export function resolvePreset(
  key: string,
  agents: PublishedAgent[],
  tools: Tool[],
) {
  const agent = agents.find((a) => "agent:" + a.published_version === key);
  if (agent) return agentPreset(agent);
  const tool = tools.find((t) => "mcp:" + t.key === key);
  if (tool) return toolPreset(tool);
}
export function picker(
  agents: PublishedAgent[],
  tools: Tool[],
  data: Info | undefined,
  q: string,
) {
  const matches = (...labels: string[]) =>
    labels.join(" ").toLowerCase().includes(q);
  const versions = new Map((data?.agents ?? []).map((a) => [a.version_id, a]));
  const matchedAgents = agents.filter((a) =>
    matches("智能体 助手 agent", a.name, a.description),
  );
  const servers = new Map<string, Tool[]>();
  for (const t of tools) {
    const hint = data?.tools?.[t.key];
    if (
      !matches(
        "mcp 工具",
        t.connection,
        t.name,
        hint?.description ?? "",
        ...Object.keys(t.parameters),
      )
    )
      continue;
    const group = servers.get(t.connection) ?? [];
    group.push(t);
    servers.set(t.connection, group);
  }
  const ready = agents.filter((a) => {
    const group = versions.get(a.published_version);
    return (
      group &&
      !group.skills.some((s) => s.mode === "unavailable") &&
      Object.values(group.connections).every((names) => names !== null)
    );
  });
  const skills = (data?.skills ?? [])
    .filter((s) => matches("skill 技能", s.name, s.description))
    .map((s) => ({
      skill: s,
      agents: ready.filter((a) =>
        versions
          .get(a.published_version)
          ?.skills.some((b) => b.id === s.id && b.mode === "automatic"),
      ),
    }));
  const assistants = ready.filter((a) => {
    const bound = Object.entries(
      versions.get(a.published_version)?.connections ?? {},
    );
    return bound.some(([name, names]) =>
      names?.some(
        (tool) =>
          matches(name, tool) ||
          servers.get(name)?.some((t) => t.name === tool),
      ),
    );
  });
  return { agents: matchedAgents, servers, skills, assistants };
}
