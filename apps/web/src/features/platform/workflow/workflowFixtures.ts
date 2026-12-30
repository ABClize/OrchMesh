import { createNode } from "./nodes";
import type { GraphNode, WorkflowGraph } from "./types";
export function exampleGraph(key: "shipping" | "packing"): WorkflowGraph {
  const shipping = key === "shipping";
  const order = { cups: "input.cups", capacity: "input.capacity" };
  const packed = { remainder: "pack.result" };
  const nodes: GraphNode[] = [
    {
      ...createNode("input", 0, shipping ? -310 : 120, []),
      name: "订单输入",
      inputs: shipping
        ? { cups: "quantity", capacity: "quantity", warehouse: "text" }
        : { cups: "quantity", capacity: "quantity" },
    },
    {
      ...createNode("math", 386, 120, []),
      id: "pack",
      name: "计算装箱",
      operator: "%",
      fields: { a: order.cups, b: order.capacity },
    },
  ];
  if (shipping)
    nodes.push(
      {
        ...createNode("agent", 772, -365, []),
        id: "stock",
        name: "核对库存",
        content: "核对库存",
        fields: { warehouse: "input.warehouse" },
        needs: ["pack"],
      },
      {
        ...createNode("condition", 772, 720, []),
        name: "判断余数",
        fields: { value: "pack.result" },
      },
      {
        ...createNode("agent", 1158, 350, []),
        id: "packaging",
        name: "包装建议",
        content: "检查尾箱",
        when: "condition.yes",
        fields: { ...order, ...packed },
      },
      {
        ...createNode("text", 1158, 885, []),
        id: "full",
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
          note: "stock.advice",
          advice: "merge.advice",
        }
      : packed,
  });
  return {
    name: shipping ? "出货复核副本" : "装箱复核副本",
    description: shipping
      ? "计算装箱，查询仓库可用箱数，并在尾箱有空位时复核包装。"
      : "计算装箱余数。",
    nodes,
  };
}
