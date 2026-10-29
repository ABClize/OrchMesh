export const agentTools = [
  {
    id: "collaboration",
    name: "调用其他智能体",
    description: "允许将部分任务交给其他已发布的智能体，并获取结果。",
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
export const agentToolNames: Record<string, string> = Object.fromEntries(
  agentTools.map((tool) => [tool.id, tool.name]),
);
