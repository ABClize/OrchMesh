import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
export type Agent = {
  id: string;
  archived?: boolean;
  name: string;
  description: string;
  published_version: string | null;
  has_unpublished_changes: boolean;
  draft_error: string | null;
  draft: {
    name: string;
    description: string;
    instructions: string;
    tools?: string[];
    knowledge_ids?: string[];
    skills?: { id: string; revision: string }[];
    mcps?: { id: string; name?: string }[];
  };
};
export type AgentChatTarget = Pick<Agent, "id" | "name" | "description">;
export type AgentMcpChoice = {
  id: string;
  name: string;
  orchmesh_enabled: boolean;
  tools: { name: string; description: string }[];
};
export type ContextItem = {
  id: string;
  content: string;
  title: string;
  enabled: boolean;
  agent_id: string | null;
};
export function useCatalogAction() {
  const query = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function action(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await work();
      await query.invalidateQueries({
        predicate: (q) =>
          [
            "agents",
            "admin",
            "memory",
            "memory-settings",
            "knowledge",
            "comments",
            "mcps",
          ].includes(String(q.queryKey[0])),
      });
      return true;
    } catch (cause) {
      setError((cause as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, action };
}
