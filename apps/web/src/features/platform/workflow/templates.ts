import { createNode } from "./nodes";
import type { GraphNode, WorkflowGraph } from "./types";

export const starters = [
  {
    key: "assistant",
    name: "智能体任务",
    description:
      "选一位助手，告诉它要查什么、交给谁看。它会按已有权限查资料并整理报告。",
    setup: "选择一位智能体",
  },
  {
    key: "approval",
    name: "金额分级复核",
    description: "智能体分析申请。金额达到 10,000 元时，须经发起人复核再交付。",
    setup: "选择一位智能体 · 人工复核",
  },
  {
    key: "quote",
    name: "报价核算",
    description: "按单价和数量计算总价，连同订单号生成报价摘要。",
    setup: "可直接试跑",
  },
  {
    key: "alert",
    name: "库存预警",
    description: "库存低于设定数量时提醒补货，否则说明库存足够。",
    setup: "可直接试跑",
  },
  {
    key: "review",
    name: "双助手审阅",
    description: "让两位助手同时检查文稿事实和表达，分别交付审阅意见。",
    setup: "选择两位助手",
  },
  {
    key: "receipt",
    name: "包装用箱复核",
    description: "按订单号查还有多少包装箱可用，请助手列出打包前要检查的事项。",
    setup: "选择库存工具和助手",
  },
] as const;
export type Starter = (typeof starters)[number]["key"];

export function template(key: "empty" | Starter): WorkflowGraph {
  if (key === "empty")
    return { name: "未命名工作流", description: "", nodes: [] };

  const { name, description } = starters.find((entry) => entry.key === key)!;
  const nodes: GraphNode[] = [];
  function add(
    operation: GraphNode["operation"],
    column: number,
    config: Partial<Omit<GraphNode, "id" | "operation" | "x">>,
  ) {
    nodes.push({
      ...createNode(operation, column * 390, 0, nodes),
      ...config,
    });
  }
  switch (key) {
    case "assistant":
      add("input", 0, { name: "开始", inputs: { request: "text" } });
      add("agent", 1, {
        name: "业务分析",
        fields: { request: "input.request" },
        content:
          "根据任务要求使用适用的技能和已授权的数据源。说明结论、依据与未确认事项。",
      });
      add("output", 2, {
        name: "交付报告",
        fields: { report: "agent.advice" },
      });
      break;
    case "approval":
      add("input", 0, {
        name: "申请资料",
        inputs: { request: "text", amount: "quantity" },
      });
      add("agent", 1, {
        y: -240,
        name: "申请分析",
        fields: { request: "input.request", amount: "input.amount" },
        content:
          "核对申请用途、金额（元）和依据。report 中写明申请内容、金额和核对结论，risk 中用文字列出风险。资料不足时明确列为未核实，不得虚构。只出具意见，不代替人工复核。",
        report_fields: { report: "text", risk: "text" },
      });
      add("condition", 1, {
        y: 290,
        name: "金额达到一万元",
        fields: { value: "input.amount" },
        operator: ">=",
        threshold: 10000,
      });
      add("human", 2, {
        name: "大额申请复核",
        content: "请核对申请金额（元）、用途和依据，确认后交付。",
        fields: {
          report: "agent.report",
          required: "condition.partial",
          risk: "agent.risk",
          amount: "input.amount",
          request: "input.request",
        },
      });
      add("output", 3, {
        name: "交付核对结果",
        fields: {
          report: "human.advice",
          reviewed: "human.reviewed",
          risk: "agent.risk",
          amount: "input.amount",
        },
      });
      break;
    case "quote":
      add("input", 0, {
        name: "报价输入",
        inputs: { order: "text", price: "quantity", count: "quantity" },
      });
      add("math", 1, {
        name: "单价乘数量",
        operator: "*",
        fields: { a: "input.price", b: "input.count" },
      });
      add("text", 2, {
        name: "报价摘要",
        content: "订单 {order} 的总价为 {total} 元。",
        fields: { order: "input.order", total: "math.result" },
      });
      add("output", 3, {
        fields: { total: "math.result", summary: "text.advice" },
      });
      break;
    case "alert":
      add("input", 0, { inputs: { sku: "text", remaining: "integer" } });
      add("condition", 1, {
        name: "余量不足 10 件",
        operator: "<",
        threshold: 10,
        fields: { value: "input.remaining" },
      });
      add("text", 2, {
        y: -230,
        name: "建议补货",
        when: "condition.yes",
        content: "{sku} 的库存为 {remaining} 件，请补货。",
        fields: { sku: "input.sku", remaining: "input.remaining" },
      });
      add("text", 2, {
        y: 230,
        name: "库存充足",
        when: "condition.no",
        content: "{sku} 暂时无需补货。",
        fields: { sku: "input.sku" },
      });
      add("merge", 3, {
        fields: { yes: "text.advice", no: "text_2.advice" },
      });
      add("output", 4, { fields: { message: "merge.advice" } });
      break;
    case "review":
      add("input", 0, { name: "待审文稿", inputs: { draft: "text" } });
      add("agent", 1, {
        y: -260,
        name: "核对事实",
        fields: { draft: "input.draft" },
        content: "找出文稿中需要核实的事实和数字，逐条说明理由。",
      });
      add("agent", 1, {
        y: 260,
        name: "审阅表达",
        fields: { draft: "input.draft" },
        content: "指出文稿中有歧义或难以理解的句子，给出修改建议。",
      });
      add("output", 2, {
        fields: { facts: "agent.advice", wording: "agent_2.advice" },
      });
      break;
    case "receipt":
      add("input", 0, { name: "订单号", inputs: { order: "text" } });
      add("mcp", 1, { name: "查询可用包装箱" });
      add("extract", 2, {
        name: "提取可用箱数",
        content: "available_boxes",
        result_kind: "integer",
        fields: { source: "mcp.result" },
      });
      add("agent", 3, {
        name: "包装复核",
        content: "根据可用箱数，列出本次包装应核对的事项。",
        fields: { available_boxes: "extract.result" },
      });
      add("output", 4, {
        fields: { available_boxes: "extract.result", advice: "agent.advice" },
      });
      break;
  }
  return { name: name + "副本", description, nodes };
}
