import { useEffect, useState } from "react";
import { useAui } from "@assistant-ui/react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCapabilities } from "@/features/chat/capabilities";
import { toolResult } from "@/features/chat/toolResult";
import { isActive, record } from "@/features/observation/model";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  Card,
  CardAction,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
import { useTrialConversations, type AgentDetail } from "./catalog";
import { DraftResources, PublishAgentDialog } from "./PublishAgentDialog";
import { TrialResult, useTrialTasks } from "./TrialResult";

const fieldNames: Record<string, string> = {
  name: "名称",
  description: "简介",
  instructions: "指令",
  tools: "工具",
  skills: "技能",
  knowledge_ids: "资料",
  mcps: "MCP 连接",
  shareable: "任务复用",
};

export function savedAgent(result: unknown) {
  const value = toolResult(result);
  const draft = record(value.definition);
  if (
    value.kind !== "orchmesh.agent-draft" ||
    value.status !== "draft" ||
    typeof value.card_id !== "string" ||
    typeof value.draft_id !== "string" ||
    typeof value.revision !== "number" ||
    typeof draft.name !== "string" ||
    typeof draft.description !== "string" ||
    typeof draft.instructions !== "string" ||
    !Array.isArray(value.changed_fields)
  )
    return null;
  return {
    card_id: value.card_id,
    id: value.draft_id,
    revision: value.revision,
    candidate: value.candidate_version,
    action: value.action,
    example: typeof value.example === "string" ? value.example : "",
    changed: value.changed_fields
      .map((name) => fieldNames[name])
      .filter(Boolean),
    draft: draft as AgentDetail["draft"],
  };
}

type Receipt = NonNullable<ReturnType<typeof savedAgent>>;

export function AgentDraftCard({
  saved,
  inherited,
}: {
  saved: Receipt;
  inherited?: boolean;
}) {
  const ownerId = useCapabilities()?.authorId;
  const { draft } = saved;
  return (
    <Card className="[overflow-wrap:anywhere]">
      <CardHeader>
        <CardTitle className="line-clamp-2 min-w-0" title={draft.name}>
          {draft.name}
        </CardTitle>
        <CardDescription>
          {saved.action === "publish"
            ? "发布核对"
            : saved.action === "trial"
              ? "试运行示例"
              : "草稿已保存"}{" "}
          · 修订 {saved.revision}
        </CardDescription>
        {!inherited && (
          <CardAction>
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                window.dispatchEvent(
                  new CustomEvent("orchmesh:agent-draft", { detail: saved.id }),
                )
              }
            >
              查看配置
            </Button>
          </CardAction>
        )}
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {draft.description && (
          <p className="max-h-24 overflow-auto whitespace-pre-wrap">
            {draft.description}
          </p>
        )}
        {!!saved.changed.length && (
          <p className="text-muted-foreground">
            已更新 {saved.changed.join("、")}
          </p>
        )}
        <DraftResources draft={draft} />
        <p className="text-sm text-muted-foreground">
          发布后所有平台用户可用 · 任务复用
          {draft.shareable ? "已开启" : "已关闭"}
        </p>
        {inherited ? (
          <p className="text-xs text-muted-foreground">
            来自原对话，仅供查看。
          </p>
        ) : (
          ownerId && <DraftActions saved={saved} ownerId={ownerId} />
        )}
      </CardContent>
    </Card>
  );
}

function DraftActions({ saved, ownerId }: { saved: Receipt; ownerId: string }) {
  const aui = useAui();
  const query = useQueryClient();
  const [edited, setEdited] = useState<string>();
  const [publishing, setPublishing] = useState<AgentDetail | null>(null);
  const path = `/agents/${encodeURIComponent(saved.id)}`;
  const detail = useQuery({
    queryKey: ["agents", "detail", saved.id],
    queryFn: ({ signal }) =>
      platformRequest<AgentDetail>(path, "GET", undefined, signal),
    refetchOnWindowFocus: true,
  });
  const conversations = useTrialConversations(ownerId);
  // Newest first. A different card for the same agent is a separate example.
  const trial = conversations.data?.find(
    (chat) =>
      chat.trial_card_id === saved.card_id &&
      chat.agent_id === saved.id &&
      chat.trial_revision != null,
  );
  const tasks = useTrialTasks(trial?.id);
  // Inline trials have their own task stream, separate from the parent chat.
  const listedStatus = trial?.trial_status;
  const taskStatus = tasks.root?.status;
  useEffect(() => {
    if (
      listedStatus &&
      isActive(listedStatus) &&
      taskStatus &&
      taskStatus !== listedStatus
    )
      void query.invalidateQueries({
        queryKey: ["conversations", ownerId],
        exact: true,
      });
  }, [listedStatus, taskStatus, ownerId, query]);
  const prompt = edited ?? tasks.root?.prompt ?? saved.example;
  const start = useMutation({
    mutationFn: (body: components["schemas"]["TrialRequest"]) =>
      platformRequest<components["schemas"]["TrialStarted"]>(
        `${path}/trials`,
        "POST",
        body,
      ),
    onSuccess: () => setEdited(undefined),
    onSettled: () =>
      Promise.all([
        query.invalidateQueries({ queryKey: ["agents"] }),
        query.invalidateQueries({ queryKey: ["conversations", ownerId] }),
      ]),
  });

  const agent = detail.data;
  const error = detail.error || conversations.error;
  if (error) return <p role="alert">{error.message}</p>;
  if (!agent || !conversations.data) return <p role="status">正在核对草稿…</p>;
  if (agent.id !== saved.id || agent.owner_id !== ownerId || agent.archived)
    return <p>当前草稿不可操作。</p>;

  // Freezing the first candidate advances the revision once. Only the
  // conversation created from this receipt can prove that transition.
  const current =
    agent.revision === saved.revision ||
    (agent.revision === saved.revision + 1 &&
      trial?.trial_revision === agent.revision &&
      !!agent.candidate_version &&
      trial.agent_version === agent.candidate_version);
  const published =
    agent.published_version &&
    agent.published_version === (trial?.agent_version ?? saved.candidate);
  const ready =
    current &&
    !agent.draft_error &&
    !start.isPending &&
    (!trial || (tasks.root && !tasks.error && !tasks.running));
  const canPublish =
    agent.candidate_version &&
    agent.has_unpublished_changes &&
    (agent.successful_trials.length > 0 || tasks.root?.status === "succeeded");
  const showExample = ready && !(saved.action === "publish" && canPublish);

  function edit() {
    // The sample and the candidate's answer stay inside the trial.
    const composer = aui.thread.composer();
    const text = composer
      .getState()
      .text.replace(/^请修改智能体草稿（ID [\w-]+）。\n/, "");
    const target = `请修改智能体草稿（ID ${saved.id}）。`;
    composer.setText(`${target}\n${text}`);
  }
  function run(revision: number) {
    const previous = start.variables;
    start.mutate({
      card_id: saved.card_id,
      prompt,
      expected_revision: revision,
      request_id:
        start.isError &&
        previous?.prompt === prompt &&
        previous.expected_revision === revision
          ? previous.request_id
          : crypto.randomUUID(),
    });
  }

  return (
    <>
      {trial && <TrialResult key={trial.id} trial={trial} tasks={tasks} />}
      {start.isPending ? (
        <p role="status">正在创建独立试运行…</p>
      ) : !current ? (
        <p role="status">
          {published
            ? "此版本已发布。"
            : "草稿已更新。请使用最新卡片试运行或发布。"}
        </p>
      ) : agent.draft_error ? (
        <p role="alert">{agent.draft_error}</p>
      ) : null}
      {showExample && (
        <>
          <label className="space-y-2 font-medium">
            试运行样例
            <Textarea
              className="max-h-48 font-normal"
              placeholder="输入用户会发给这个智能体的消息"
              value={prompt}
              maxLength={32000}
              onChange={(event) => setEdited(event.target.value)}
            />
          </label>
          <p className="text-xs text-muted-foreground">
            只发送上面的样例。试运行使用独立对话，不读写个人记忆。
            {!!agent.mcp_names.length &&
              `可能使用你的 MCP 连接执行真实操作（${agent.mcp_names.join("、")}）。`}
          </p>
          {saved.action === "publish" && (
            <p role="status">
              {agent.has_unpublished_changes
                ? "请先成功试运行当前草稿。"
                : "当前版本已发布。"}
            </p>
          )}
        </>
      )}
      {start.error && <p role="alert">{start.error.message}</p>}
      <div className="flex flex-wrap gap-2">
        {showExample && (
          <Button
            size="sm"
            disabled={!prompt.trim()}
            onClick={() => run(agent.revision)}
          >
            {trial ? "重新试运行" : "试运行"}
          </Button>
        )}
        {ready && canPublish && (
          <Button
            variant={showExample ? "outline" : "default"}
            size="sm"
            disabled={detail.isFetching}
            onClick={async () => {
              const fresh = await detail.refetch();
              if (
                fresh.isSuccess &&
                fresh.data.id === agent.id &&
                fresh.data.owner_id === ownerId &&
                fresh.data.revision === agent.revision &&
                fresh.data.candidate_version === agent.candidate_version
              )
                setPublishing(fresh.data);
            }}
          >
            核对发布
          </Button>
        )}
        <Button variant="outline" size="sm" onClick={edit}>
          {current ? "对话修改" : "对话修改最新稿"}
        </Button>
      </div>
      {publishing && (
        <PublishAgentDialog
          agent={publishing}
          trialId={
            trial
              ? (publishing.successful_trials.find(
                  (item) =>
                    item.id === tasks.root?.id &&
                    item.conversation_id === trial.id,
                )?.id ?? "")
              : undefined
          }
          onClose={() => setPublishing(null)}
          onPublished={() => setPublishing(null)}
        />
      )}
    </>
  );
}
