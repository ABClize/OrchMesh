import type { components } from "@/lib/api-schema";

type ApiNode = components["schemas"]["GraphNode"];
// The API defaults missing config on save. New canvas nodes carry an explicit
// fields object even before their first connection.
export type GraphNode = Pick<ApiNode, "id" | "name" | "operation" | "x" | "y"> &
  Partial<Omit<ApiNode, "id" | "name" | "operation" | "x" | "y" | "fields">> & {
    fields: NonNullable<ApiNode["fields"]>;
  };
export type WorkflowGraph = Omit<
  components["schemas"]["WorkflowGraph"],
  "nodes"
> & { nodes: GraphNode[] };
export type Operation = GraphNode["operation"];
export type Port = {
  key: string;
  label: string;
  type:
    "quantity" | "integer" | "text" | "boolean" | "branch" | "any" | "control";
};
