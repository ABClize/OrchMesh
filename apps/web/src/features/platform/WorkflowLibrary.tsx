import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "./catalog";
import { Drafts } from "./workflow/Drafts";
type Flow = components["schemas"]["WorkflowInfo"];
export function WorkflowLibrary({
  agents,
  ownerId,
}: {
  agents: PublishedAgent[];
  ownerId: string;
}) {
  const query = useQuery({
    queryKey: ["agents", "workflows", ownerId],
    queryFn: ({ signal }) =>
      platformRequest<Flow[]>("/workflows", "GET", undefined, signal),
  });
  if (query.error)
    return (
      <p role="alert">
        {query.error.message}{" "}
        <Button
          variant="outline"
          size="sm"
          onClick={() => void query.refetch()}
        >
          重试
        </Button>
      </p>
    );
  if (!query.data) return <p role="status">正在读取工作流…</p>;
  return (
    <div className="mx-auto grid w-full max-w-3xl gap-4">
      <Drafts ownerId={ownerId} agents={agents} flows={query.data} />
    </div>
  );
}
