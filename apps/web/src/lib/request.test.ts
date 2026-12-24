// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { platformRequest } from "./platform";
import { getToken, setToken } from "./session";

const network = vi.fn<typeof fetch>();
let api: typeof import("./api").api;

beforeEach(async () => {
  network.mockReset();
  vi.stubGlobal("fetch", network);
  vi.useFakeTimers();
  setToken("test-token");
  api = (await import("./api")).api;
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const reads = {
  conversations: async (signal?: AbortSignal) => {
    const { data } = await api.GET("/api/conversations", {
      baseUrl: "http://orchmesh.test",
      signal,
    });
    return data;
  },
  "latest request": (signal?: AbortSignal) =>
    platformRequest(
      "/tasks/task/session-history?after=-1&limit=1",
      "GET",
      undefined,
      signal,
    ),
};

test.each(Object.entries(reads))(
  "%s automatically recovers from a single Failed to fetch without a manual reload",
  async (_name, read) => {
    network
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(Response.json([]));

    const result = read().catch((error: unknown) => error);
    await vi.runAllTimersAsync();
    expect(await result).toEqual([]);
    expect(network).toHaveBeenCalledTimes(2);
    const [input, init] = network.mock.calls[1];
    const headers = input instanceof Request ? input.headers : init?.headers;
    expect(new Headers(headers).get("Authorization")).toBe("Bearer test-token");
  },
);

test.each(Object.entries(reads))(
  "%s bounds retries and explains a persistent connection failure",
  async (_name, read) => {
    network.mockRejectedValue(new TypeError("Failed to fetch"));
    const result = read().catch((error: unknown) => error);
    await vi.runAllTimersAsync();
    expect(await result).toMatchObject({
      message: expect.stringContaining("连接中断"),
    });
    expect(network).toHaveBeenCalledTimes(3);
  },
);

test.each(Object.entries(reads))(
  "%s cancels a pending retry when its view is closed",
  async (_name, read) => {
    network.mockRejectedValue(new TypeError("Failed to fetch"));
    const controller = new AbortController();
    const result = read(controller.signal).catch((error: unknown) => error);
    await vi.advanceTimersByTimeAsync(0);
    controller.abort();
    await vi.runAllTimersAsync();
    expect(await result).toMatchObject({ name: "AbortError" });
    expect(network).toHaveBeenCalledOnce();
  },
);

test("an expired login is handled immediately without retrying", async () => {
  network.mockResolvedValue(new Response(null, { status: 401 }));
  await expect(reads.conversations()).resolves.toBeUndefined();
  expect(network).toHaveBeenCalledOnce();
  expect(getToken()).toBeNull();
});

test.each(["POST", "PUT", "DELETE"])(
  "%s is never replayed after an unconfirmed network failure",
  async (method) => {
    network.mockRejectedValue(new TypeError("Failed to fetch"));
    await expect(
      platformRequest("/conversations/task/runs", method, { prompt: "once" }),
    ).rejects.toThrow("Failed to fetch");
    await vi.runAllTimersAsync();
    expect(network).toHaveBeenCalledOnce();
  },
);

test("the typed run submission is never replayed after a network failure", async () => {
  network.mockRejectedValue(new TypeError("Failed to fetch"));
  await expect(
    api.POST("/api/conversations/{conversation_id}/runs", {
      baseUrl: "http://orchmesh.test",
      params: { path: { conversation_id: "conversation" } },
      body: { text: "once", request_id: "request" },
    }),
  ).rejects.toThrow("Failed to fetch");
  await vi.runAllTimersAsync();
  expect(network).toHaveBeenCalledOnce();
});

test("model validation explains the capacity conflict without returning private input", async () => {
  network.mockResolvedValue(
    Response.json(
      {
        detail: [
          {
            loc: ["body"],
            type: "value_error",
            msg: "Value error, 输出上限必须小于上下文窗口，预留输入空间。",
            input: { api_key: "never-display" },
          },
        ],
      },
      { status: 422 },
    ),
  );
  await expect(
    platformRequest("/settings/models", "PUT", {}),
  ).rejects.toMatchObject({
    message: "输出上限必须小于上下文窗口，预留输入空间。",
    status: 422,
  });
});
