import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "../catalog";
import type { GraphNode, Port } from "./types";

export type Preset = Pick<GraphNode, "name" | "binding" | "tool" | "subflow">;
type Flow = NonNullable<GraphNode["subflow"]>;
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

export const flowPreset = (subflow: Flow): Preset => ({
  name: subflow.name.slice(0, 100),
  subflow,
});

export const presetOp = (preset: Preset) =>
  preset.subflow ? "subflow" : preset.tool ? "mcp" : "agent";
export const presetToken = (preset: Preset) =>
  presetOp(preset) +
  ":" +
  (preset.subflow?.version_id ??
    preset.tool?.key ??
    preset.binding?.version_id);

// Resolve drop data against the current, user-scoped lists. A drag can originate
// outside the app. Never accept a graph or a binding from the data transfer.
export function resolvePreset(
  key: string,
  agents: PublishedAgent[],
  tools: Tool[],
  flows: Flow[] = [],
) {
  const agent = agents.find((a) => "agent:" + a.published_version === key);
  if (agent) return agentPreset(agent);
  const tool = tools.find((t) => "mcp:" + t.key === key);
  if (tool) return toolPreset(tool);
  const flow = flows.find((f) => "subflow:" + f.version_id === key);
  if (flow) return flowPreset(flow);
}
export function picker(
  agents: PublishedAgent[],
  tools: Tool[],
  data: Info | undefined,
  q: string,
  options?: Map<string, Port[]>,
) {
  const ports = (preset: Preset) => options?.get(presetToken(preset)) ?? [];
  const available = (preset: Preset) => !options || ports(preset).length > 0;
  const fieldNames = (preset: Preset, ...fields: Record<string, unknown>[]) =>
    options
      ? ports(preset).flatMap((p) => [p.key, p.label])
      : fields.flatMap((f) => Object.keys(f));
  agents = agents.filter((a) => available(agentPreset(a)));
  const matches = (...labels: string[]) =>
    labels.join(" ").toLowerCase().includes(q);
  const versions = new Map((data?.agents ?? []).map((a) => [a.version_id, a]));
  const matchedAgents = agents.filter((a) =>
    matches("智能体 助手 agent", a.name, a.description),
  );
  const servers = new Map<string, Tool[]>();
  for (const t of tools) {
    if (!available(toolPreset(t))) continue;
    const hint = data?.tools?.[t.key];
    if (
      !matches(
        "mcp 工具",
        t.connection,
        t.name,
        hint?.description ?? "",
        ...fieldNames(toolPreset(t), t.parameters),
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
  const flows = (data?.subflows ?? []).filter(
    (f) =>
      available(flowPreset(f)) &&
      matches(
        "工作流 子流程 subflow",
        f.name,
        ...fieldNames(flowPreset(f), f.inputs, f.outputs),
      ),
  );
  return { agents: matchedAgents, servers, skills, assistants, flows };
}
