import { selectedCapabilities, type CapabilitySelection } from "./capabilities";
import type { Snapshot } from "./store";
import { getToken, watchSession } from "../../lib/session";
import { api } from "../../lib/api";
import { validationMessage } from "../../lib/request";
import { nativeSkillText } from "./skillTokens";
import type { AgentChatTarget } from "../platform/catalog";
type AgentSelection = Pick<
  AgentChatTarget,
  "id" | "published_version" | "blank"
>;

const pending = new Map<
  string,
  { text: string; identity: string; id: string }
>();
watchSession(() => pending.clear());

function tooLong(field: "text" | "quote") {
  return new Error(
    field === "quote"
      ? "引用超过 32,000 个字符，请缩短引用后再发送。"
      : "消息超过 32,000 个字符，请缩短内容或上传为附件。",
  );
}

function checkLength(text: string, field: "text" | "quote") {
  // Pydantic counts Unicode code points, including each emoji only once.
  if (text.length > 32000 && Array.from(text).length > 32000)
    throw tooLong(field);
}

async function createConversation(
  projectId: string | null = null,
  agent?: AgentSelection,
) {
  const { data, error } = await api.POST("/api/conversations", {
    body: {
      project_id: projectId,
      ...(agent
        ? {
            agent_id: agent.id,
            expected_published_version: agent.published_version,
            ...(agent.blank ? { memory_enabled: false } : {}),
          }
        : {}),
    },
  });
  if (error || !data)
    throw new Error(
      agent ? "创建对话失败，请返回智能体库确认已发布版本。" : "创建对话失败",
    );
  return data;
}

export async function sendPrompt(
  id: string,
  text: string,
  capabilities: CapabilitySelection = { skills: [] },
  quote?: string,
  expectedVersion?: string | null,
  delegableIds: string[] = [],
  readBack?: () => Promise<Snapshot | undefined>,
) {
  const skills = selectedCapabilities(text, capabilities).skills.map(
    ({ id, revision, kind }) => ({ id, revision, kind }),
  );
  const selected = {
    ...(skills.length ? { skills } : {}),
    ...(delegableIds.length
      ? { delegable_file_ids: [...new Set(delegableIds)].sort() }
      : {}),
    ...(quote ? { quote } : {}),
    ...(expectedVersion ? { expected_published_version: expectedVersion } : {}),
  };
  const prompt = nativeSkillText(text);
  checkLength(prompt, "text");
  if (quote) checkLength(quote, "quote");
  const identity = JSON.stringify(selected);
  const previous = pending.get(id);
  const requestId =
    previous?.text === text && previous.identity === identity
      ? previous.id
      : crypto.randomUUID();
  const request = { text, identity, id: requestId };
  pending.set(id, request);
  try {
    const { data, error, response } = await api.POST(
      "/api/conversations/{conversation_id}/runs",
      {
        params: { path: { conversation_id: id } },
        body: {
          text: prompt,
          ...selected,
          request_id: requestId,
        },
      },
    );
    if ((!error || response.status < 500) && pending.get(id) === request)
      pending.delete(id);
    if (error) {
      const detail = (error as { detail?: unknown }).detail;
      if (response.status === 422 && Array.isArray(detail)) {
        const field = detail[0]?.loc?.[1];
        if (
          detail[0]?.type === "string_too_long" &&
          (field === "quote" || field === "text")
        )
          throw tooLong(field);
        throw new Error(validationMessage(detail));
      }
      throw new Error(
        typeof detail === "string" && /[\u4e00-\u9fff]/.test(detail)
          ? detail
          : response.status === 409
            ? "已有任务运行，请稍后再试。"
            : "发送失败，请检查连接后重试。",
      );
    }
    return data.id;
  } catch (error) {
    // Only a lost response or server failure leaves a pending request.
    // A different user message, even with identical text, proves nothing.
    if (readBack && pending.get(id) === request) {
      const frame = await readBack();
      const taskId = frame?.messages.findLast(
        (message) =>
          message.role === "user" && message.request_id === requestId,
      )?.task_id;
      if (taskId && pending.get(id) === request) {
        pending.delete(id);
        return taskId;
      }
    }
    throw error;
  }
}

// Keep creation separate from submission so a failed first send can retry in
// the same conversation. No request is retried without another user action.
export function createDraftSender(
  projectId: string | null = null,
  agent?: AgentSelection,
) {
  let conversation: string | null = null;
  const session = getToken();
  return async (
    text: string,
    reasoning = "default",
    modelId?: string,
    capabilities?: CapabilitySelection,
    uploadInputs?: (id: string) => Promise<void>,
  ) => {
    if (getToken() !== session) throw new Error("登录状态已改变，请重新登录。");
    checkLength(nativeSkillText(text), "text");
    conversation ??= (await createConversation(projectId, agent)).id;
    if (getToken() !== session) throw new Error("登录状态已改变，请重新登录。");
    const preference = await api.PUT(
      "/api/conversations/{conversation_id}/reasoning",
      {
        params: { path: { conversation_id: conversation } },
        body: { reasoning, ...(modelId ? { model_id: modelId } : {}) },
      },
    );
    if (preference.error) throw new Error("保存思考设置失败，请重试。");
    if (getToken() !== session) throw new Error("登录状态已改变，请重新登录。");
    const id = conversation;
    if (uploadInputs) {
      await uploadInputs(id);
      if (getToken() !== session)
        throw new Error("登录状态已改变，请重新登录。");
    }
    await sendPrompt(
      id,
      text,
      capabilities,
      undefined,
      agent?.published_version,
      [],
      async () => {
        // A new chat has no event stream yet. Check the existing conversation
        // once without creating or submitting anything else.
        if (getToken() !== session) return;
        const response = await api
          .GET("/api/conversations/{conversation_id}", {
            params: { path: { conversation_id: id } },
            signal: AbortSignal.timeout(10_000),
          })
          .catch(() => undefined);
        return response?.data;
      },
    );
    return id;
  };
}
