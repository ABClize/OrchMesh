import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import type { WorkflowGraph } from "./types";
type Schema = components["schemas"];
export type Draft = Omit<Schema["DraftDocument"], "graph"> & {
  graph: WorkflowGraph;
};
export type Listing = Schema["DraftSummary"];
export type Release = Omit<Schema["WorkflowSnapshot"], "graph"> & {
  graph: WorkflowGraph;
};
export type Trial = Schema["WorkflowTrial"];
export const directory = "/workflows/drafts";
export const route = (id: string) => directory + "/" + encodeURIComponent(id);
export async function loadDraft(id: string) {
  return platformRequest<Draft>(route(id));
}
export function exportGraph(graph: WorkflowGraph) {
  const file = new Blob([JSON.stringify(graph, null, 2)], {
    type: "application/json",
  });
  const url = URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url;
  a.download = (graph.name.trim() || "workflow") + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
