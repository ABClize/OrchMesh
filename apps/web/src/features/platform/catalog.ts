import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";

type AgentSummary = {
  id: string;
  name: string;
  description: string;
};

export type PublishedAgent = AgentSummary & {
  mcp_count?: number;
  requires_mcp?: boolean;
  published_version: string;
  tools: string[];
  shareable: boolean;
};

export type AgentChatTarget = PublishedAgent & { blank?: boolean };

export type Agent = AgentSummary & {
  archived?: boolean;
  published_version: string | null;
  revision: number;
  candidate_version: string | null;
  has_unpublished_changes: boolean;
  draft_error: string | null;
  draft: {
    name: string;
    description: string;
    instructions: string;
    shareable?: boolean;
    tools?: string[];
    knowledge_ids?: string[];
    skills?: { id: string; revision: string }[];
    mcps?: { id: string; name?: string }[];
  };
};
export type AgentDetail = Agent & {
  owner_id: string;
  mcp_names: string[];
  published_has_mcp?: boolean;
  successful_trials: {
    id: string;
    conversation_id: string;
    prompt: string;
    result: string;
    model: string;
    tools: string[];
    failed_tools?: string[];
  }[];
};

export function useTrialConversations(ownerId: string, enabled = true) {
  return useQuery({
    queryKey: ["conversations", ownerId],
    enabled,
    queryFn: ({ signal }) =>
      platformRequest<components["schemas"]["ConversationRead"][]>(
        "/conversations",
        "GET",
        undefined,
        signal,
      ),
  });
}

export function usePublishedAgents(enabled = true) {
  return useQuery({
    queryKey: ["agents", "market"],
    queryFn: ({ signal }) =>
      platformRequest<PublishedAgent[]>("/agents", "GET", undefined, signal),
    enabled,
    refetchOnWindowFocus: true,
  });
}

export function startTrial(agent: Agent) {
  return platformRequest<{ id: string }>("/conversations", "POST", {
    agent_id: agent.id,
    trial_revision: agent.revision,
  });
}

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
      void query.invalidateQueries({ queryKey: ["agents"] });
      return false;
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, action };
}
