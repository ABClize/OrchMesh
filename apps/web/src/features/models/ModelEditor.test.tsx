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
import { ModelEditor } from "./ModelEditor";
import { ModelSettings } from "./ModelSettings";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";
import { useLeaveConfirmation } from "@/lib/unsavedChanges";
import { platformRequest } from "@/lib/platform";
import type { Profile } from "./types";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  useLeaveConfirmation.setState({ pending: null });
  vi.resetAllMocks();
});

test("model catalog refresh updates an untouched editor without a leave warning", async () => {
  let catalog = { models: [model], default: model.key, revision: "r1" };
  vi.mocked(platformRequest).mockImplementation(async () => catalog);
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ModelSettings />
      <LeaveConfirmation />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "编辑 Test" }));
  catalog = {
    models: [{ ...model, name: "Remote model" }],
    default: "other",
    revision: "r2",
  };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["model-settings"] });
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(screen.getByLabelText("显示名称")).toHaveProperty(
    "value",
    "Remote model",
  );
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  client.clear();
});

test("model catalog refresh retains real edits and their revision for conflict checks", async () => {
  let catalog = { models: [model], default: model.key, revision: "r1" };
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") throw new Error("版本冲突");
    return catalog;
  });
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ModelSettings />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: "编辑 Test" }));
  fireEvent.change(screen.getByLabelText("显示名称"), {
    target: { value: "Local model" },
  });
  catalog = {
    models: [{ ...model, name: "Remote model" }],
    default: "other",
    revision: "r2",
  };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["model-settings"] });
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(screen.getByLabelText("显示名称")).toHaveProperty(
    "value",
    "Local model",
  );
  fireEvent.click(screen.getByRole("button", { name: "保存模型" }));
  await screen.findByText("版本冲突");
  expect(platformRequest).toHaveBeenLastCalledWith(
    "/settings/models",
    "PUT",
    expect.objectContaining({ name: "Local model", revision: "r1" }),
  );
  client.clear();
});
const model: Profile = {
  key: "stable",
  name: "Test",
  id: "wire",
  base_url: "https://example.com",
  api: "openai-completions",
  provider: "openai",
  thinking_format: null,
  reasoning_efforts: null,
  supported_efforts: ["high"],
  has_key: true,
};
function setup() {
  const saved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ModelEditor
        model={model}
        creating={false}
        catalog={{ models: [model], default: "stable", revision: "revision" }}
        onClose={vi.fn()}
        onSaved={saved}
      />
    </QueryClientProvider>,
  );
  return saved;
}
test("editing retains the hidden credential and saves a revision with native DSH capabilities", async () => {
  vi.mocked(platformRequest).mockResolvedValue({});
  const saved = setup();
  expect((screen.getByLabelText("API 密钥") as HTMLInputElement).value).toBe(
    "",
  );
  fireEvent.change(screen.getByLabelText("显示名称"), {
    target: { value: "Renamed" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存模型" }));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(platformRequest).toHaveBeenCalledWith(
    "/settings/models",
    "PUT",
    expect.objectContaining({
      key: "stable",
      name: "Renamed",
      api_key: "",
      reasoning_efforts: null,
      revision: "revision",
    }),
  );
});
test("failed connection test keeps the draft and never saves it", async () => {
  vi.mocked(platformRequest).mockRejectedValue(new Error("连接失败"));
  const saved = setup();
  fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
  await screen.findByText("连接失败");
  expect(saved).not.toHaveBeenCalled();
  expect(screen.getByLabelText("显示名称")).toHaveProperty("value", "Test");
  expect(platformRequest).toHaveBeenCalledWith(
    "/settings/models/probe?test=true",
    "POST",
    expect.any(Object),
  );
});

test("custom route capacities are saved with the model configuration", async () => {
  vi.mocked(platformRequest).mockResolvedValue({});
  const saved = setup();
  fireEvent.change(screen.getByLabelText("上下文窗口（tokens）"), {
    target: { value: "8192" },
  });
  fireEvent.change(screen.getByLabelText("输出上限（tokens）"), {
    target: { value: "1024" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存模型" }));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(platformRequest).toHaveBeenCalledWith(
    "/settings/models",
    "PUT",
    expect.objectContaining({
      context_window: 8192,
      max_output_tokens: 1024,
      api_key: "",
    }),
  );
});
