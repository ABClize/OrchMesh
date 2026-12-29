import { createNode, orderInputs } from "./nodes";
import type { GraphNode, WorkflowGraph } from "./types";

export const starters = [
  {
    key: "packing",
    name: "装箱复核",
    description: "输入总杯数和每箱容量，计算箱数、尾箱杯数与空位。",
    setup: "可直接试跑",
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
    description: "按库存余量判断是否补货，汇合两条分支生成提示。",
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
    name: "订单签收复核",
    description: "按订单号查签收回执，提取 available_boxes 后交给助手复核。",
    setup: "配置 MCP 和助手",
  },
  {
    key: "shipping",
    name: "出货复核",
    description: "查询仓库、计算装箱，尾箱有空位时额外复核包装。",
    setup: "选择两位助手",
  },
] as const;
export type Starter = (typeof starters)[number]["key"];

export function template(key: "empty" | Starter): WorkflowGraph {
  if (key === "empty")
    return { name: "未命名工作流", description: "", nodes: [] };
  if (key !== "shipping" && key !== "packing") {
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
        add("mcp", 1, { name: "查询签收回执" });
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
  const shipping = key === "shipping";
  const order = { cups: "input.cups", capacity: "input.capacity" };
  const packed = {
    boxes: "pack.boxes",
    last_box_cups: "pack.last_box_cups",
    empty_slots: "pack.empty_slots",
  };
  const nodes: GraphNode[] = [
    {
      ...createNode("input", 0, shipping ? -310 : 120, []),
      name: "订单输入",
      inputs: orderInputs(shipping),
    },
    { ...createNode("pack", 386, 120, []), fields: order },
  ];
  if (shipping)
    nodes.push(
      {
        ...createNode("stock", 772, -365, []),
        fields: { warehouse: "input.warehouse" },
        needs: ["pack"],
      },
      {
        ...createNode("condition", 772, 720, []),
        name: "判断尾箱空位",
        fields: { value: "pack.empty_slots" },
      },
      {
        ...createNode("packaging", 1158, 350, []),
        when: "condition.yes",
        fields: { ...order, ...packed },
      },
      {
        ...createNode("full", 1158, 885, []),
        name: "整箱说明",
        when: "condition.no",
        content: "全部装满。",
      },
      {
        ...createNode("merge", 1544, 630, []),
        fields: { yes: "packaging.advice", no: "full.advice" },
      },
    );
  nodes.push({
    ...createNode("output", shipping ? 1930 : 772, shipping ? -95 : 120, []),
    fields: shipping
      ? {
          ...packed,
          available_boxes: "stock.available_boxes",
          advice: "merge.advice",
        }
      : packed,
  });
  return {
    name: shipping ? "出货复核副本" : "装箱复核副本",
    description: shipping
      ? "计算装箱，查询仓库可用箱数，并在尾箱有空位时复核包装。"
      : "按总杯数和每箱容量计算所需箱数、尾箱杯数和空位。",
    nodes,
  };
}
