// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { PromptSettings } from "./PromptSettings";
import { platformRequest } from "@/lib/platform";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
const defaults = {
  continuation: "Default continuation",
  assistant: "Default assistant",
  platform: "Default platform",
};
const catalog = { prompts: defaults, defaults, revision: "r1" };
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
test("cached prompt settings refresh without becoming unsaved edits", async () => {
  const current = {
    ...catalog,
    prompts: { ...defaults, assistant: "Current assistant" },
    revision: "r2",
  };
  vi.mocked(platformRequest).mockResolvedValue(current);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(["prompt-settings"], catalog);
  render(
    <QueryClientProvider client={client}>
      <PromptSettings />
    </QueryClientProvider>,
  );
  await waitFor(() =>
    expect(client.getQueryData(["prompt-settings"])).toEqual(current),
  );
  expect(screen.getByLabelText("默认助手（OrchMesh）")).toHaveProperty(
    "value",
    "Current assistant",
  );
  expect(screen.queryByText(/有未保存的修改/)).toBeNull();
  client.clear();
});

test("prompt refresh preserves edits and saves against their original revision", async () => {
  let current = catalog;
  vi.mocked(platformRequest).mockImplementation(async () => current);
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <PromptSettings />
    </QueryClientProvider>,
  );
  const field = await screen.findByLabelText("默认助手（OrchMesh）");
  fireEvent.change(field, { target: { value: "Local assistant" } });
  current = {
    ...catalog,
    prompts: { ...defaults, assistant: "Remote assistant" },
    revision: "r2",
  };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["prompt-settings"] });
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(field).toHaveProperty("value", "Local assistant");
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("版本冲突"));
  fireEvent.click(screen.getByRole("button", { name: "保存提示词" }));
  await screen.findByRole("alert");
  expect(platformRequest).toHaveBeenLastCalledWith("/settings/prompts", "PUT", {
    prompts: { ...defaults, assistant: "Local assistant" },
    revision: "r1",
  });
  expect(field).toHaveProperty("value", "Local assistant");
  fireEvent.click(screen.getByRole("button", { name: "撤销修改" }));
  expect(field).toHaveProperty("value", "Remote assistant");
  expect(screen.queryByText(/有未保存的修改/)).toBeNull();
  client.clear();
});

test("saving prompts clears dirty state and advances the revision for the next edit", async () => {
  let saved = catalog;
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT")
      saved = {
        ...saved,
        prompts: { ...defaults, assistant: "Saved assistant" },
        revision: "r2",
      };
    return saved;
  });
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <PromptSettings />
    </QueryClientProvider>,
  );
  fireEvent.change(await screen.findByLabelText("默认助手（OrchMesh）"), {
    target: { value: "Saved assistant" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存提示词" }));
  await screen.findByText(/新任务将使用这些提示词/);
  expect(screen.queryByText(/有未保存的修改/)).toBeNull();
  fireEvent.change(screen.getByLabelText("默认助手（OrchMesh）"), {
    target: { value: "Next edit" },
  });
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("保存失败"));
  fireEvent.click(screen.getByRole("button", { name: "保存提示词" }));
  await screen.findByRole("alert");
  expect(platformRequest).toHaveBeenLastCalledWith("/settings/prompts", "PUT", {
    prompts: { ...defaults, assistant: "Next edit" },
    revision: "r2",
  });
  client.clear();
});
test("restore is staged until save and failed saves keep the edited prompt", async () => {
  const defaults = {
    continuation: "Default continuation",
    assistant: "Default assistant",
    platform: "Default platform",
  };
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") throw new Error("保存失败");
    return {
      prompts: { ...defaults, assistant: "Custom" },
      defaults,
      revision: "r1",
    };
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <PromptSettings />
    </QueryClientProvider>,
  );
  fireEvent.click(
    await screen.findByRole("button", {
      name: "恢复默认助手（OrchMesh）默认提示词",
    }),
  );
  expect(screen.getByLabelText("默认助手（OrchMesh）")).toHaveProperty(
    "value",
    "Default assistant",
  );
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.some(([, method]) => method === "PUT"),
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "保存提示词" }));
  await waitFor(() =>
    expect(screen.getByRole("alert").textContent).toContain("保存失败"),
  );
  expect(screen.getByLabelText("默认助手（OrchMesh）")).toHaveProperty(
    "value",
    "Default assistant",
  );
  expect(platformRequest).toHaveBeenCalledWith("/settings/prompts", "PUT", {
    prompts: defaults,
    revision: "r1",
  });
});
