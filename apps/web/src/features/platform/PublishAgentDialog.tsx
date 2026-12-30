import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { platformRequest } from "@/lib/platform";
import { toolLabel } from "@/lib/toolLabels";
import { agentToolLabels, sharingNotice } from "./agentTools";
import { useCatalogAction, type AgentDetail } from "./catalog";

export function PublishAgentDialog({
  agent,
  trialId,
  onClose,
  onPublished,
}: {
  agent: AgentDetail;
  trialId?: string;
  onClose: () => void;
  onPublished: () => void;
}) {
  const { draft, successful_trials: trials, candidate_version } = agent;
  const [selection, setSelection] = useState(
    trialId ?? (trials.length === 1 ? trials[0].id : ""),
  );
  const chosen = trials.find((trial) => trial.id === selection);
  const { busy, error, action } = useCatalogAction();
  const blocked =
    agent.draft_error ||
    (!candidate_version || !trials.length
      ? "请先成功试运行当前草稿，再回来选择发布依据。"
      : !agent.has_unpublished_changes
        ? "这个版本已发布。"
        : "");
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle className="pr-6">确认发布 {agent.name}</DialogTitle>
          <DialogDescription>
            {candidate_version && (
              <>候选版本 {candidate_version.slice(0, 8)} · </>
            )}
            发布后，所有用户都能使用这个版本。
            {agent.published_version && "已受理的任务仍使用原版本。"}
          </DialogDescription>
        </DialogHeader>
        {!blocked && agent.published_has_mcp && (
          <p className="rounded-lg border p-3 text-sm">
            换版后，其他用户授予旧版的个人 MCP
            授权将失效。进行中的任务如果依赖这些授权，后续调用可能失败。请尽量等任务结束后再发布。
          </p>
        )}
        {blocked ? (
          <p role="status">{blocked}</p>
        ) : (
          <>
            <p className="text-xs text-muted-foreground">
              最近成功的试运行，最多显示 12 条输入和结果摘要。
            </p>
            <NativeSelect
              className="w-full min-w-0"
              aria-label="选择试运行记录"
              value={selection}
              onChange={(event) => setSelection(event.target.value)}
              disabled={busy}
            >
              <NativeSelectOption disabled value="">
                选择一次满意的试运行
              </NativeSelectOption>
              {trials.map((trial) => (
                <NativeSelectOption key={trial.id} value={trial.id}>
                  {trial.id.slice(0, 8)} · {trial.prompt.slice(0, 36)}
                </NativeSelectOption>
              ))}
            </NativeSelect>
            {chosen && (
              <div className="min-w-0 space-y-2 rounded-lg border p-3">
                <p className="max-h-24 overflow-auto whitespace-pre-wrap font-medium">
                  {chosen.prompt}
                </p>
                <p className="max-h-40 overflow-auto whitespace-pre-wrap">
                  {chosen.result || "无文字摘要，请核对原试运行记录。"}
                </p>
                <p className="text-xs text-muted-foreground">
                  试运行模型 {chosen.model} ·{" "}
                  {chosen.tools.length
                    ? "成功调用 " + chosen.tools.map(toolLabel).join("、")
                    : "未记录成功的工具调用"}
                </p>
                {!!chosen.failed_tools?.length && (
                  <p className="text-sm text-destructive">
                    「{chosen.failed_tools.map(toolLabel).join("」「")}
                    」的部分调用失败或结果未确认，请核对试运行记录。
                  </p>
                )}
              </div>
            )}
          </>
        )}
        <DraftResources draft={draft} />
        <div className="space-y-2 text-muted-foreground">
          {draft.shareable && <p>已允许任务复用。{sharingNotice}</p>}
          {!!draft.mcps?.length && (
            <p>
              此版本需要 MCP 连接（
              {agent.mcp_names.join("、") || "连接不可用"}
              ），其他使用者需单独授权自己的连接。
            </p>
          )}
          {!!draft.knowledge_ids?.length && (
            <p>
              已绑定 {draft.knowledge_ids.length} 份资料，回答可能包含资料内容。
            </p>
          )}
        </div>
        {error && (
          <p role="alert" className="text-destructive">
            {error}
          </p>
        )}
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button
            disabled={busy || !chosen || !!blocked}
            onClick={async () => {
              if (
                chosen &&
                (await action(() =>
                  platformRequest(`/agents/${agent.id}/publish`, "POST", {
                    expected_revision: agent.revision,
                    trial_task_id: chosen.id,
                  }),
                ))
              )
                onPublished();
            }}
          >
            确认发布
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function DraftResources({ draft }: { draft: AgentDetail["draft"] }) {
  return (
    <details>
      <summary className="cursor-pointer">查看指令与资源</summary>
      <p className="my-2 max-h-40 overflow-auto whitespace-pre-wrap">
        {draft.instructions}
      </p>
      <p className="text-muted-foreground">
        {agentToolLabels(draft.tools, draft.mcps?.length).join(" · ") ||
          "专注对话"}{" "}
        · {draft.skills?.length ?? 0} 个技能 ·{" "}
        {draft.knowledge_ids?.length ?? 0} 份资料
      </p>
    </details>
  );
}
