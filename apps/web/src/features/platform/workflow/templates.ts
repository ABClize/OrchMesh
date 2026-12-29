import { createNode, orderInputs } from "./nodes";
import type { GraphNode, WorkflowGraph } from "./types";

export function template(key: "empty" | "packing" | "shipping"): WorkflowGraph {
  if (key === "empty")
    return { name: "未命名工作流", description: "", nodes: [] };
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
