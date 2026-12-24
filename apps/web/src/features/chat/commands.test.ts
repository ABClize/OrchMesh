// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "../../lib/api";
import { createDraftSender, sendPrompt } from "./commands";
import { skillDirective } from "./skillTokens";

beforeEach(() => {
  vi.spyOn(api, "PUT").mockResolvedValue({
    data: {},
    response: new Response(),
  } as never);
});
afterEach(() => vi.restoreAllMocks());

test("quoted references travel as context and do not select skills", async () => {
  const post = vi
    .spyOn(api, "POST")
    .mockResolvedValue({ data: {}, response: new Response() } as never);
  const quote = ":skill[agent-creator]{name=invalid}\n/another-skill";
  await sendPrompt("quote-chat", "解释这段话", { skills: [] }, quote);
  expect(post).toHaveBeenCalledWith(
    "/api/conversations/{conversation_id}/runs",
    {
      params: { path: { conversation_id: "quote-chat" } },
      body: {
        text: "解释这段话",
        quote,
        request_id: expect.any(String),
      },
    },
  );
});

test("changing a quote after an uncertain failure creates a different request", async () => {
  const post = vi.spyOn(api, "POST");
  post.mockResolvedValueOnce({
    error: { detail: "offline" },
    response: new Response(null, { status: 503 }),
  } as never);
  post.mockResolvedValueOnce({ data: {}, response: new Response() } as never);
  await expect(
    sendPrompt("quote-retry", "解释", { skills: [] }, "第一段"),
  ).rejects.toThrow();
  await sendPrompt("quote-retry", "解释", { skills: [] }, "第二段");
  const requestId = (request: { body?: { request_id?: string } } | undefined) =>
    request?.body?.request_id;
  expect(requestId(post.mock.calls[0][1])).not.toBe(
    requestId(post.mock.calls[1][1]),
  );
});

test.each([
  { kind: "draft", id: "private-id", name: "agent-creator" },
  { kind: "published", id: "builtin:agent-creator", name: "agent-creator" },
  { kind: "published", id: "builtin:skill-creator", name: "skill-creator" },
  {
    kind: "published",
    id: "00000000-0000-4000-8000-000000000001",
    name: "agent-creator",
  },
] as const)(
  "skill chip $id submits its exact reference after paste or restore",
  async ({ kind, id, name }) => {
    const skill = {
      id,
      revision: "frozen-revision",
      name,
      kind,
      description: "",
      category: "",
    };
    const post = vi
      .spyOn(api, "POST")
      .mockResolvedValue({ data: {}, response: new Response() } as never);
    await sendPrompt("chip-chat", `${skillDirective(skill)} 创建智能体`);
    expect(post).toHaveBeenCalledWith(
      "/api/conversations/{conversation_id}/runs",
      {
        params: { path: { conversation_id: "chip-chat" } },
        body: {
          text: `/${name} 创建智能体`,
          skills: [{ id, revision: "frozen-revision", kind }],
          request_id: expect.any(String),
        },
      },
    );
  },
);

test("invalid chip references never submit a run", async () => {
  const post = vi.spyOn(api, "POST");
  await expect(
    sendPrompt("bad-chip", ":skill[agent-creator]{name=invalid}"),
  ).rejects.toThrow("技能引用不完整");
  expect(post).not.toHaveBeenCalled();
});

test("retry identity includes the exact file sharing scope in any order", async () => {
  const post = vi.spyOn(api, "POST").mockResolvedValue({
    error: { detail: "offline" },
    response: new Response(null, { status: 503 }),
  } as never);
  for (const ids of [["b", "a"], ["a", "b"], ["b"], []]) {
    await expect(
      sendPrompt(
        "delegate-retry",
        "分工",
        { skills: [] },
        undefined,
        undefined,
        ids,
      ),
    ).rejects.toThrow();
  }
  const calls = post.mock.calls.map((call) => {
    const request: {
      body: { request_id: string; delegable_file_ids?: string[] };
    } = call[1];
    return request.body;
  });
  expect(calls[0].delegable_file_ids).toEqual(["a", "b"]);
  expect(calls[1]).toEqual(calls[0]);
  expect(calls[2].delegable_file_ids).toEqual(["b"]);
  expect(calls[3].delegable_file_ids).toBeUndefined();
  expect(new Set(calls.map((body) => body.request_id)).size).toBe(3);
});

test("a failed first send retains the created conversation for explicit retry", async () => {
  const post = vi.spyOn(api, "POST");
  post.mockResolvedValueOnce({
    data: { id: "draft-1" },
    response: new Response(),
  } as never);
  post.mockResolvedValueOnce({
    error: { detail: "busy" },
    response: new Response(null, { status: 409 }),
  } as never);
  post.mockResolvedValueOnce({ data: {}, response: new Response() } as never);
  const send = createDraftSender();
  await expect(send("first")).rejects.toThrow("已有任务运行");
  expect(post).toHaveBeenCalledTimes(2);
  await expect(send("retry")).resolves.toBe("draft-1");
  expect(post).toHaveBeenCalledTimes(3);
  expect(post.mock.calls[2]).toEqual([
    "/api/conversations/{conversation_id}/runs",
    {
      params: { path: { conversation_id: "draft-1" } },
      body: {
        text: "retry",
        request_id: expect.any(String),
      },
    },
  ]);
});

test("failed creation cannot submit a run", async () => {
  const post = vi
    .spyOn(api, "POST")
    .mockRejectedValue(new TypeError("offline"));
  await expect(createDraftSender()("hello")).rejects.toThrow("offline");
  expect(post).toHaveBeenCalledTimes(1);
});

test("failed submission is reported rather than treated as accepted", async () => {
  vi.spyOn(api, "POST").mockResolvedValue({
    error: { detail: "failed" },
    response: new Response(null, { status: 500 }),
  } as never);
  await expect(sendPrompt("draft-1", "hello")).rejects.toThrow("发送失败");
});

test("signing out during creation must not start a run in the changed session", async () => {
  localStorage.setItem("access_token", "old-session");
  const post = vi.spyOn(api, "POST").mockImplementationOnce(async () => {
    localStorage.removeItem("access_token");
    return { data: { id: "draft-2" }, response: new Response() } as never;
  });
  await expect(createDraftSender()("hello")).rejects.toThrow("登录状态已改变");
  expect(post).toHaveBeenCalledTimes(1);
});

test("first prompt creates its conversation in the selected project", async () => {
  const post = vi.spyOn(api, "POST");
  post.mockResolvedValueOnce({
    data: { id: "project-chat" },
    response: new Response(),
  } as never);
  post.mockResolvedValueOnce({ data: {}, response: new Response() } as never);
  await expect(createDraftSender("project-one")("hello")).resolves.toBe(
    "project-chat",
  );
  expect(post.mock.calls[0]).toEqual([
    "/api/conversations",
    { body: { project_id: "project-one" } },
  ]);
});

test.each([
  [500, "请求处理失败，请先核对操作结果，避免重复提交。", "核对操作结果"],
  [503, "unavailable", "发送失败"],
] as const)(
  "HTTP %i retains the request identity only for an explicit retry",
  async (status, detail, message) => {
    const post = vi.spyOn(api, "POST");
    post.mockResolvedValueOnce({
      error: { detail },
      response: new Response(null, { status }),
    } as never);
    post.mockResolvedValueOnce({ data: {}, response: new Response() } as never);
    const send = () => sendPrompt("durable-retry", "same operation");
    await expect(send()).rejects.toThrow(message);
    expect(post).toHaveBeenCalledTimes(1);
    await send();
    expect(post.mock.calls[0]).toEqual(post.mock.calls[1]);
  },
);

test("an agent draft creates nothing until submission and retries in the selected agent conversation", async () => {
  const post = vi.spyOn(api, "POST");
  post.mockResolvedValueOnce({
    data: { id: "agent-chat" },
    response: new Response(),
  } as never);
  post.mockResolvedValueOnce({
    error: { detail: "busy" },
    response: new Response(null, { status: 409 }),
  } as never);
  post.mockResolvedValueOnce({ data: {}, response: new Response() } as never);
  const send = createDraftSender(null, {
    id: "mermaid-agent",
    published_version: "version-1",
  });
  expect(post).not.toHaveBeenCalled();

  await expect(send("画一张流程图")).rejects.toThrow("已有任务运行");
  expect(post.mock.calls[0]).toEqual([
    "/api/conversations",
    {
      body: {
        project_id: null,
        agent_id: "mermaid-agent",
        expected_published_version: "version-1",
      },
    },
  ]);
  await expect(send("画一张流程图")).resolves.toBe("agent-chat");
  for (const nth of [2, 3]) {
    expect(post).toHaveBeenNthCalledWith(
      nth,
      "/api/conversations/{conversation_id}/runs",
      expect.objectContaining({
        body: expect.objectContaining({
          expected_published_version: "version-1",
        }),
      }),
    );
  }
  expect(
    post.mock.calls.filter((call) => call[0] === "/api/conversations"),
  ).toHaveLength(1);
});

test("first prompt persists chosen effort before sending and cannot send if persistence fails", async () => {
  const post = vi.spyOn(api, "POST").mockResolvedValueOnce({
    data: { id: "effort-chat" },
    response: new Response(),
  } as never);
  vi.mocked(api.PUT).mockResolvedValueOnce({
    error: { detail: "offline" },
    response: new Response(null, { status: 503 }),
  } as never);
  const send = createDraftSender();
  await expect(send("hello", "high")).rejects.toThrow("保存思考设置失败");
  expect(post).toHaveBeenCalledTimes(1);
  expect(api.PUT).toHaveBeenCalledWith(
    "/api/conversations/{conversation_id}/reasoning",
    {
      params: { path: { conversation_id: "effort-chat" } },
      body: { reasoning: "high" },
    },
  );
});

test("the blank upgrade path opts out of memory and pins the chosen version on both requests", async () => {
  const post = vi.spyOn(api, "POST").mockResolvedValue({
    data: { id: "blank-test" },
    response: new Response(),
  } as never);
  await createDraftSender(null, {
    id: "report",
    published_version: "v2",
    blank: true,
  })("开始");
  expect(post).toHaveBeenCalledWith("/api/conversations", {
    body: {
      agent_id: "report",
      project_id: null,
      memory_enabled: false,
      expected_published_version: "v2",
    },
  });
  expect(post).toHaveBeenCalledWith(
    "/api/conversations/{conversation_id}/runs",
    {
      params: { path: { conversation_id: "blank-test" } },
      body: {
        text: "开始",
        request_id: expect.any(String),
        expected_published_version: "v2",
      },
    },
  );
});

function submittedId(request: { body: { request_id: string } }) {
  return request.body.request_id;
}

test("a 5xx receipt can identify an earlier request and must retire its retry id", async () => {
  const post = vi
    .spyOn(api, "POST")
    .mockResolvedValueOnce({
      error: { detail: "unknown" },
      response: new Response(null, { status: 503 }),
    } as never)
    .mockResolvedValueOnce({
      data: { id: "fresh" },
      response: new Response(),
    } as never);
  const readBack = vi.fn(async () => ({
    task_id: "newer-window",
    status: "running" as const,
    read_only: false,
    messages: [
      {
        id: "accepted:0",
        task_id: "accepted",
        role: "user" as const,
        request_id: submittedId(post.mock.calls[0][1]),
        content: "相同问题",
        timestamp: 1,
      },
    ],
  }));
  const send = () =>
    sendPrompt(
      "confirmed",
      "相同问题",
      { skills: [] },
      "引用",
      undefined,
      [],
      readBack,
    );
  await expect(send()).resolves.toBe("accepted");
  expect(post).toHaveBeenCalledOnce();
  await expect(send()).resolves.toBe("fresh");
  expect(readBack).toHaveBeenCalledOnce();
  expect(submittedId(post.mock.calls[0][1])).not.toBe(
    submittedId(post.mock.calls[1][1]),
  );
});

test("a definite rejection never waits for a receipt", async () => {
  const readBack = vi.fn();
  vi.spyOn(api, "POST").mockResolvedValueOnce({
    error: { detail: "拒绝执行" },
    response: new Response(null, { status: 403 }),
  } as never);
  await expect(
    sendPrompt(
      "declined",
      "请求",
      { skills: [] },
      "引用",
      undefined,
      [],
      readBack,
    ),
  ).rejects.toThrow("拒绝执行");
  expect(readBack).not.toHaveBeenCalled();
});

test.each(["network", "server", "rejected"])(
  "first send verifies only uncertain admission against the created conversation (%s)",
  async (outcome) => {
    const post = vi.spyOn(api, "POST").mockResolvedValueOnce({
      data: { id: "first-receipt" },
      response: new Response(),
    } as never);
    if (outcome === "network")
      post.mockRejectedValueOnce(new TypeError("offline"));
    else
      post.mockResolvedValueOnce({
        error: { detail: "拒绝请求" },
        response: new Response(null, {
          status: outcome === "server" ? 500 : 403,
        }),
      } as never);
    const get = vi.spyOn(api, "GET").mockImplementationOnce(
      async () =>
        ({
          data: {
            task_id: "accepted",
            status: "running",
            messages: [
              {
                role: "user",
                task_id: "accepted",
                request_id: submittedId(post.mock.calls[1][1]),
              },
            ],
          },
          response: new Response(),
        }) as never,
    );
    const send = createDraftSender();
    if (outcome === "rejected") {
      await expect(send("第一条消息")).rejects.toThrow("拒绝请求");
      expect(get).not.toHaveBeenCalled();
    } else {
      await expect(send("第一条消息")).resolves.toBe("first-receipt");
      expect(get).toHaveBeenCalledExactlyOnceWith(
        "/api/conversations/{conversation_id}",
        {
          params: { path: { conversation_id: "first-receipt" } },
          signal: expect.any(AbortSignal),
        },
      );
    }
    expect(post).toHaveBeenCalledTimes(2);
  },
);

test("first send rejects an oversized prompt before creating an empty chat", async () => {
  const post = vi
    .spyOn(api, "POST")
    .mockRejectedValue(new Error("unexpected request"));
  await expect(createDraftSender()("字".repeat(32001))).rejects.toThrow(
    /消息.*32,000/,
  );
  expect(post).not.toHaveBeenCalled();
});

test("the server can identify an oversized quote without blaming the network", async () => {
  vi.spyOn(api, "POST").mockResolvedValue({
    error: { detail: [{ loc: ["body", "quote"], type: "string_too_long" }] },
    response: new Response(null, { status: 422 }),
  } as never);
  await expect(
    sendPrompt("chat", "解释", { skills: [] }, "引用"),
  ).rejects.toThrow(/引用.*32,000/);
});
