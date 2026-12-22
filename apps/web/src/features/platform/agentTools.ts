export const sharingNotice =
  "委派方填写共享说明（share_as）后，同一主任务下的其他获授权助手可复用任务并领取全部交付物。后续回答默认只交给原委派方，用户明确同意后才继续共享成果。";

export const agentTools = [
  {
    id: "collaboration",
    name: "调用其他智能体",
    description: "允许委派任务、复用已共享的任务并领取结果。",
  },
  {
    id: "execution",
    name: "代码执行",
    description:
      "允许运行代码，处理数据、读取和生成文件。代码在隔离环境中执行。",
  },
  {
    id: "web",
    name: "访问网页",
    description: "允许读取网页内容。平台配置搜索服务后，也可搜索网页。",
  },
] as const;
const agentToolNames: Record<string, string> = Object.fromEntries(
  agentTools.map((tool) => [tool.id, tool.name]),
);

export function agentToolLabels(tools: readonly string[] = [], mcpCount = 0) {
  const labels = tools.map((tool) => agentToolNames[tool] ?? tool);
  if (mcpCount > 0) labels.unshift(`${mcpCount} 个 MCP 连接`);
  return labels;
}
