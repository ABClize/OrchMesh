import { beforeEach, expect, test } from "vitest";
import { toThreadMessages, useChat, type PiMessage } from "./store";

beforeEach(() => useChat.getState().reset());

test("reconnect snapshot plus deltas preserves content blocks and replaces final message", () => {
  useChat.getState().snapshot({
    messages: [
      {
        role: "assistant",
        timestamp: 1,
        content: [{ type: "text", text: "hello" }],
      },
    ],
    status: "running",
    run_id: "run",
    cursor: 10,
  });
  useChat.getState().event({
    type: "message_update",
    assistantMessageEvent: {
      type: "text_delta",
      contentIndex: 0,
      delta: " world",
    },
  });
  expect(useChat.getState().messages[0].content).toEqual([
    { type: "text", text: "hello world" },
  ]);
  useChat.getState().event({
    type: "message_end",
    message: {
      role: "assistant",
      timestamp: 1,
      content: [{ type: "text", text: "authoritative" }],
    },
  });
  expect(useChat.getState().messages).toHaveLength(1);
  expect(useChat.getState().messages[0].content).toEqual([
    { type: "text", text: "authoritative" },
  ]);
});

test("Pi tool results attach to original call without becoming duplicate bubbles", () => {
  const messages = toThreadMessages([
    {
      role: "assistant",
      content: [
        {
          type: "toolCall",
          id: "call1",
          name: "bash",
          arguments: { command: "pwd" },
        },
      ],
    },
    {
      role: "toolResult",
      toolCallId: "call1",
      content: [{ type: "text", text: "/workspace" }],
    },
  ]);
  expect(messages).toHaveLength(1);
  expect(messages[0].content).toEqual([
    expect.objectContaining({
      type: "tool-call",
      toolCallId: "call1",
      result: "/workspace",
    }),
  ]);
});

test("changing conversation clears its private activity snapshot", () => {
  useChat.setState({
    activity: {
      requests: [{ id: "pending", kind: "approval", sessionId: "private" }],
      inbox: { "next-step": [], "next-turn": [] },
      children: [],
    },
  });
  useChat.getState().reset();
  expect(useChat.getState().activity).toBeNull();
});

test("identical replies retain their actual Task origin and official message IDs", () => {
  const messages: PiMessage[] = ["task-one", "task-two"].flatMap((task_id) => [
    { role: "user", task_id, timestamp: 1, content: "same prompt" },
    {
      role: "assistant",
      task_id,
      timestamp: 1,
      content: [{ type: "text", text: "same response" }],
    },
  ]);
  const original = structuredClone(messages);
  const projected = toThreadMessages(messages);
  expect(projected.map((message) => message.id)).toEqual([
    "pi-msg:0",
    "pi-msg:1",
    "pi-msg:2",
    "pi-msg:3",
  ]);
  expect(
    projected.map((message) => message.metadata?.custom?.orchmeshTaskId),
  ).toEqual(["task-one", "task-one", "task-two", "task-two"]);
  expect(messages).toEqual(original);
});

test("merged assistant steps preserve Task navigation, Pi metadata and raw tool identity", () => {
  const projected = toThreadMessages([
    {
      role: "assistant",
      task_id: "task-tools",
      content: [
        { type: "thinking", thinking: "checking" },
        { type: "toolCall", id: "raw-call", name: "bash", arguments: {} },
      ],
    },
    {
      role: "toolResult",
      task_id: "task-tools",
      toolCallId: "raw-call",
      content: [{ type: "text", text: "tool result" }],
    },
    {
      role: "assistant",
      task_id: "task-tools",
      stopReason: "stop",
      content: [{ type: "text", text: "final response" }],
    },
  ]);
  expect(projected).toHaveLength(1);
  expect(projected[0].metadata).toMatchObject({
    steps: [{ messageId: "pi-step:0" }, { messageId: "pi-step:2" }],
    custom: {
      orchmeshTaskId: "task-tools",
      pi: { stopReason: "stop" },
    },
  });
  expect(projected[0].content).toEqual(
    expect.arrayContaining([
      expect.objectContaining({
        type: "tool-call",
        toolCallId: "raw-call",
        toolName: "bash",
        result: "tool result",
      }),
    ]),
  );
});

test("streamed message updates and reconnect snapshots preserve the same Task and bubble", () => {
  useChat.getState().event({
    type: "message_start",
    message: { role: "assistant", task_id: "stream-task", content: [] },
  });
  useChat.getState().event({
    type: "message_update",
    assistantMessageEvent: { type: "text_delta", contentIndex: 0, delta: "hi" },
  });
  const live = toThreadMessages(useChat.getState().messages, "running")[0];
  const final: PiMessage = {
    role: "assistant",
    task_id: "stream-task",
    content: [{ type: "text", text: "hi there" }],
    stopReason: "stop",
  };
  useChat.getState().event({ type: "message_end", message: final });
  const ended = toThreadMessages(useChat.getState().messages)[0];
  useChat.getState().snapshot({
    messages: [structuredClone(final)],
    status: "completed",
    run_id: "stream-task",
    cursor: 1,
  });
  const reloaded = toThreadMessages(useChat.getState().messages)[0];
  expect(live.id).toBe(ended.id);
  expect(reloaded).toEqual(ended);
  for (const message of [live, ended, reloaded])
    expect(message.metadata?.custom?.orchmeshTaskId).toBe("stream-task");
});

test("legacy history and assistant groups with mixed origins get no misleading Task", () => {
  useChat.getState().snapshot({
    messages: [{ role: "assistant", content: [{ type: "text", text: "old" }] }],
    status: "completed",
    run_id: "latest-task",
    cursor: 1,
  });
  expect(
    toThreadMessages(useChat.getState().messages)[0].metadata?.custom
      ?.orchmeshTaskId,
  ).toBeUndefined();
  const mixed = toThreadMessages([
    {
      role: "assistant",
      task_id: "one",
      content: [{ type: "text", text: "one" }],
    },
    {
      role: "assistant",
      task_id: "two",
      content: [{ type: "text", text: "two" }],
    },
  ]);
  expect(mixed).toHaveLength(1);
  expect(mixed[0].metadata?.custom?.orchmeshTaskId).toBeUndefined();
});
