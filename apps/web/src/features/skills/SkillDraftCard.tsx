import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { platformRequest } from "@/lib/platform";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  type Draft,
  openSkillDraft,
  openSkillTrial,
  statusLabels,
} from "./authoring";

export function savedSkill(
  result: unknown,
): { draft_id: string; name: string; version: number } | null {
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
    return value?.kind === "orchmesh.skill-draft" &&
      typeof value.draft_id === "string" &&
      typeof value.name === "string" &&
      Number.isInteger(value.version)
      ? value
      : null;
  } catch {
    return null;
  }
}
export const SkillDraftCard: ToolCallMessagePartComponent = ({ result }) => {
  const saved = savedSkill(result);
  return saved ? <DraftCard saved={saved} /> : null;
};
function DraftCard({
  saved,
}: {
  saved: NonNullable<ReturnType<typeof savedSkill>>;
}) {
  const query = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const detail = useQuery({
    queryKey: ["skill-draft", saved.draft_id],
    queryFn: ({ signal }) =>
      platformRequest<Draft>(
        `/skill-authoring/drafts/${saved.draft_id}`,
        "GET",
        undefined,
        signal,
      ),
    refetchOnWindowFocus: true,
  });
  async function action(kind: "trial" | "submit") {
    if (!detail.data) return;
    setBusy(true);
    setError("");
    try {
      const result = await platformRequest<{ conversation_id?: string }>(
        `/skill-authoring/drafts/${saved.draft_id}/${kind}`,
        "POST",
        { version: detail.data.version, request_id: crypto.randomUUID() },
      );
      await query.invalidateQueries({
        queryKey: ["skill-draft", saved.draft_id],
      });
      await query.invalidateQueries({ queryKey: ["skill-drafts"] });
      if (result.conversation_id) openSkillTrial(result.conversation_id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle>{detail.data?.name ?? saved.name}</CardTitle>
        <CardDescription>
          已保存到我的技能{" "}
          {detail.data && (
            <Badge variant="outline">{statusLabels[detail.data.status]}</Badge>
          )}
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p className="text-sm text-muted-foreground">
          {detail.data ? detail.data.description : "正在读取当前状态…"}
        </p>
        {detail.data?.submissions[0]?.reason && (
          <p className="whitespace-pre-wrap text-sm">
            审核说明（v{detail.data.submissions[0].version}）：
            {detail.data.submissions[0].reason}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => openSkillDraft(saved.draft_id)}
          >
            查看技能
          </Button>
          <Button
            variant="outline"
            disabled={busy || !detail.data}
            onClick={() => void action("trial")}
          >
            试用
          </Button>
          {detail.data?.status !== "approved" && (
            <Button
              disabled={busy || !detail.data || !!detail.data.pending_id}
              onClick={() => void action("submit")}
            >
              提交审核
            </Button>
          )}
        </div>
        {(error || detail.error) && (
          <p role="alert">{error || detail.error?.message}</p>
        )}
        {detail.error && (
          <Button variant="outline" onClick={() => void detail.refetch()}>
            重新读取
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
