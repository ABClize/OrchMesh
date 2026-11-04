import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";

export function savedAgent(result: unknown): {
  draft_id: string;
  definition: { name: string; description: string };
} | null {
  try {
    const text =
      typeof result === "string"
        ? result
        : Array.isArray(result)
          ? result
              .filter((p) => p?.type === "text")
              .map((p) => p.text)
              .join("")
          : "";
    const value = JSON.parse(text);
    return value?.kind === "orchmesh.agent-draft" &&
      value.status === "draft" &&
      typeof value.draft_id === "string" &&
      typeof value.definition?.name === "string" &&
      typeof value.definition?.description === "string"
      ? value
      : null;
  } catch {
    return null;
  }
}

export const AgentDraftCard: ToolCallMessagePartComponent = ({ result }) => {
  const saved = savedAgent(result);
  return saved ? (
    <Card>
      <CardHeader>
        <CardTitle>{saved.definition.name}</CardTitle>
        <CardDescription>已保存到我的智能体</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground">
          {saved.definition.description}
        </p>
        <div>
          <Button
            variant="outline"
            onClick={() =>
              window.dispatchEvent(
                new CustomEvent("orchmesh:agent-draft", {
                  detail: saved.draft_id,
                }),
              )
            }
          >
            查看配置
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          可在智能体库试运行，确认后再发布。
        </p>
      </CardContent>
    </Card>
  ) : null;
};
