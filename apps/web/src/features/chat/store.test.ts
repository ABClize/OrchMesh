import { beforeEach, expect, test } from "vitest";
import { chatBusy, convertMessage, useChat, type Snapshot } from "./store";

beforeEach(() => useChat.getState().reset());

const user = (task: string) => ({
  id: task + ":0",
  task_id: task,
  role: "user" as const,
  timestamp: 123,
  content: task,
});
const reply = {
  id: "current:1",
  task_id: "current",
  timestamp: 456,
  role: "assistant",
  content: [{ type: "text" as const, text: "preview" }],
  status: "running",
} satisfies Snapshot["messages"][number];
const initial: Snapshot = {
  messages: [user("past"), user("current"), reply],
  status: "running",
  task_id: "current",
  read_only: false,
};
const frame: Snapshot = {
  ...initial,
  status: "succeeded",
  messages: [
    user("current"),
    {
      ...reply,
      status: "succeeded",
      content: [{ type: "text", text: "committed" }],
    },
  ],
};

test("reconnecting replaces a preview with the authoritative task and keeps its identity", () => {
  const chat = useChat.getState();
  chat.snapshot(initial);
  const live = convertMessage(useChat.getState().messages[2]);
  const saved = { ...frame, messages: [user("past"), ...frame.messages] };
  chat.snapshot(saved);
  const final = convertMessage(useChat.getState().messages[2]);
  expect(live.id).toBe(final.id);
  expect(final.status).toEqual({ type: "complete", reason: "stop" });
  expect(final.content).toEqual([{ type: "text", text: "committed" }]);
  expect(final.metadata).toMatchObject({
    runId: "current",
    custom: { orchmeshTaskId: "current" },
  });
  chat.snapshot(structuredClone(saved));
  expect(convertMessage(useChat.getState().messages[2])).toEqual(final);
});

test("task frames replace only the anchored suffix and preserve earlier references", () => {
  const chat = useChat.getState();
  chat.snapshot(initial);
  chat.updateTask(frame);
  chat.updateTask(frame);
  const saved = useChat.getState().messages;
  expect(saved[0]).toBe(initial.messages[0]);
  expect(saved).toEqual([user("past"), ...frame.messages]);
  for (const invalid of [
    { task_id: "other" },
    { messages: [] },
    { messages: [reply] },
    { messages: [user("current"), user("past")] },
  ]) {
    expect(() => chat.updateTask({ ...frame, ...invalid })).toThrow();
  }
  expect(useChat.getState().messages).toBe(saved);
});

test("a delayed frame cannot reopen a stopping task or prevent its completion", () => {
  const chat = useChat.getState();
  chat.snapshot({ ...initial, status: "cancelling" });
  chat.updateTask({
    ...frame,
    status: "waiting",
    pending_actions: [
      { task_id: "current", parent_id: null, name: "agent", actions: [] },
    ],
  });
  expect(useChat.getState()).toMatchObject({
    status: "cancelling",
    pending_actions: [],
  });
  chat.snapshot({ ...initial, status: "running" });
  expect(useChat.getState().status).toBe("cancelling");
  chat.updateTask({ ...frame, status: "cancelled" });
  expect(chatBusy(useChat.getState())).toBe(false);
  chat.reset();
  expect(useChat.getState()).toMatchObject({
    task_id: null,
    messages: [],
    status: "idle",
    pending_actions: [],
    submitting: false,
  });
});

test("message status belongs to that reply even while a later task is active", () => {
  for (const [status, type] of [
    ["waiting", "requires-action"],
    ["running", "running"],
    ["failed", "incomplete"],
    ["expired", "incomplete"],
    ["cancelled", "incomplete"],
    ["succeeded", "complete"],
  ] as const) {
    expect(convertMessage({ ...reply, status }).status?.type).toBe(type);
  }
  const question = convertMessage({
    ...user("old"),
    task_id: null,
    content: "正文\n\n引用内容：\n> 原样",
    quote: "第一行\n> 第二行",
  });
  expect(question.metadata?.custom).toEqual({
    quote: { text: "第一行\n> 第二行" },
  });
  expect(question.content).toBe("正文\n\n引用内容：\n> 原样");
  expect(question.createdAt).toEqual(new Date(123));
  expect(
    convertMessage({ ...reply, task_id: null }).metadata?.custom
      ?.orchmeshTaskId,
  ).toBeUndefined();
});

test("only an unanswered tool has undefined result, including on history reload", () => {
  const tool = {
    type: "tool-call" as const,
    toolName: "ask_user_question",
    toolCallId: "question",
    args: { questions: [] },
    isError: false,
  };
  const message = convertMessage({
    ...reply,
    content: [{ ...tool, result: "" }, tool],
  });
  expect(message.content).toEqual([
    { ...tool, result: "" },
    { ...tool, result: undefined },
  ]);
});
