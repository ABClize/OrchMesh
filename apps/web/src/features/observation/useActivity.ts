import { useQuery } from "@tanstack/react-query";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";

type Item = components["schemas"]["ActivityItem"];

export function useActivity(ownerId: string, poll: boolean) {
  return useQuery({
    queryKey: ["activity", ownerId],
    queryFn: ({ signal }) =>
      platformRequest<Item[]>("/activity", "GET", undefined, signal),
    enabled: poll,
    refetchInterval: poll ? 3500 : false,
    staleTime: 1500,
  });
}
