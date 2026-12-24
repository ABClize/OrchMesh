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
import type { Catalog, Profile } from "./types";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  useLeaveConfirmation.setState({ pending: null });
  vi.resetAllMocks();
});

function renderSettings() {
  const client = new QueryClient();
  render(
    <QueryClientProvider client={client}>
      <ModelSettings />
    </QueryClientProvider>,
  );
  return client;
}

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
  const client = renderSettings();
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
function setup(profile = model, providers?: Catalog["providers"]) {
  const saved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ModelEditor
        model={profile}
        creating={false}
        catalog={{
          models: [profile],
          default: "stable",
          revision: "revision",
          providers,
        }}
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

const providers = [
  { key: "project", name: "自动识别 / 自定义", base_url: "", api: model.api },
  {
    key: "openai",
    name: "OpenAI",
    api: "openai-responses",
    base_url: "https://api.openai.com/v1",
  },
  {
    key: "anthropic",
    name: "Anthropic",
    api: "anthropic-messages",
    base_url: "https://api.anthropic.com",
  },
  { key: "alibaba", name: "阿里云百炼", base_url: "", api: model.api },
];

test("switching providers sets protocol and address, clearing keys and old reasoning settings", async () => {
  const saved = setup(
    {
      ...model,
      reasoning_efforts: { high: "high" },
      thinking_format: "deepseek",
    },
    providers,
  );
  const provider = screen.getByLabelText("模型所属厂商");
  const key = screen.getByLabelText("API 密钥");
  fireEvent.change(key, { target: { value: "draft-key" } });
  fireEvent.change(provider, { target: { value: "anthropic" } });
  expect(screen.getByLabelText("接口协议")).toHaveProperty(
    "value",
    "anthropic-messages",
  );
  expect(screen.getByLabelText("API 地址")).toHaveProperty(
    "value",
    "https://api.anthropic.com",
  );
  expect(key).toHaveProperty("value", "");
  expect(key).toHaveProperty("required", true);
  expect(screen.getByLabelText("思考强度参数（JSON，可选）")).toHaveProperty(
    "value",
    "",
  );
  expect(screen.getByLabelText("思考参数格式")).toHaveProperty("value", "auto");
  fireEvent.change(provider, { target: { value: "alibaba" } });
  expect(screen.getByLabelText("接口协议")).toHaveProperty(
    "value",
    "openai-completions",
  );
  expect(screen.getByLabelText("API 地址")).toHaveProperty("value", "");
  expect(screen.getByText(/WorkspaceId/)).toBeTruthy();
  const address =
    "https://ws-test.cn-beijing.maas.aliyuncs.com/compatible-mode/v1";
  fireEvent.change(screen.getByLabelText("API 地址"), {
    target: { value: address },
  });
  fireEvent.change(key, { target: { value: "new-key" } });
  fireEvent.click(screen.getByRole("button", { name: "保存模型" }));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(platformRequest).toHaveBeenCalledWith(
    "/settings/models",
    "PUT",
    expect.objectContaining({
      base_url: address,
      provider: "alibaba",
      api_key: "new-key",
      reasoning_efforts: null,
      thinking_format: null,
    }),
  );
});

test("offline configuration check previews efforts without saving or testing the live route", async () => {
  vi.mocked(platformRequest).mockResolvedValue({
    ok: true,
    efforts: [
      { id: "low", label: "low" },
      { id: "xhigh", label: "xhigh" },
    ],
  });
  const saved = setup();
  fireEvent.click(screen.getByRole("button", { name: "检查配置" }));
  await screen.findByText(/低 \/ 极高/);
  expect(saved).not.toHaveBeenCalled();
  expect(platformRequest).toHaveBeenCalledExactlyOnceWith(
    "/settings/models/probe?test=false",
    "POST",
    expect.objectContaining({ api_key: "", revision: "revision" }),
  );
  fireEvent.change(screen.getByLabelText("API 地址"), {
    target: { value: "https://new.example.com/v1" },
  });
  expect(screen.queryByText(/低 \/ 极高/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
  expect(platformRequest).toHaveBeenCalledTimes(1);
});

test("runtime overview shows the effective setting and source without a configured model", async () => {
  vi.mocked(platformRequest).mockResolvedValue({
    revision: "environment",
    default: "",
    models: [],
    runtime: [
      {
        label: "数据库",
        value: "外部 PostgreSQL",
        source: "ORCHMESH_DATABASE_URL",
      },
    ],
  });
  const client = renderSettings();
  await screen.findByText(/尚未配置模型/);
  expect(screen.getByRole("heading", { name: "运行配置" })).toBeTruthy();
  expect(screen.getByText("数据库")).toBeTruthy();
  expect(screen.getByText("外部 PostgreSQL")).toBeTruthy();
  expect(screen.getByText("ORCHMESH_DATABASE_URL")).toBeTruthy();
  client.clear();
});

const search = {
  enabled: true,
  api: "anthropic-messages",
  base_url: "https://search.example.org",
  model: "search-one",
  revision: "environment",
  has_key: true,
  status: "已启用",
};
const searchCatalog = {
  models: [],
  revision: "environment",
  default: "",
  search,
};

test("search changes keep their original revision and require a fresh credential on a new endpoint", async () => {
  let catalog = searchCatalog;
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") throw new Error("搜索设置已更新");
    return catalog;
  });
  const client = renderSettings();
  await screen.findByText("已启用");
  expect(screen.getByText(/search-one/)).toBeTruthy();
  expect(screen.getByText("环境配置")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "配置搜索" }));
  const secret = screen.getByLabelText("搜索 API 密钥");
  expect(secret).toHaveProperty("required", false);
  fireEvent.change(secret, { target: { value: "old-key" } });
  fireEvent.change(screen.getByLabelText("搜索协议"), {
    target: { value: "dashscope" },
  });
  expect(secret).toHaveProperty("value", "");
  expect(secret).toHaveProperty("required", true);
  const endpoint = "https://ws-test.cn-beijing.maas.aliyuncs.com/api/v1";
  fireEvent.change(screen.getByLabelText("搜索 API 地址"), {
    target: { value: endpoint },
  });
  fireEvent.change(screen.getByLabelText("搜索模型 ID"), {
    target: { value: "qwen4-max" },
  });
  fireEvent.change(secret, { target: { value: "new-key" } });
  catalog = {
    ...catalog,
    search: { ...search, model: "search-two", revision: "r2" },
  };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["model-settings"] });
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  fireEvent.click(screen.getByRole("button", { name: "保存搜索设置" }));
  await screen.findByText("搜索设置已更新");
  expect(platformRequest).toHaveBeenLastCalledWith("/settings/search", "PUT", {
    enabled: true,
    api: "dashscope",
    base_url: endpoint,
    model: "qwen4-max",
    api_key: "new-key",
    revision: "environment",
  });
  expect(screen.getByLabelText("搜索模型 ID")).toHaveProperty(
    "value",
    "qwen4-max",
  );
  client.clear();
});

test("a failed live test cannot present a prior offline preview as a successful connection", async () => {
  vi.mocked(platformRequest)
    .mockResolvedValueOnce({ ok: true, efforts: [] })
    .mockRejectedValueOnce(new Error("连接失败"));
  setup();
  fireEvent.click(screen.getByRole("button", { name: "检查配置" }));
  await screen.findByText(/配置检查通过/);
  fireEvent.click(screen.getByRole("button", { name: "测试连接" }));
  await screen.findByText("连接失败");
  expect(screen.queryByText(/连接成功/)).toBeNull();
});

test("an automatically detected vendor is visible and stays read-only on edit", async () => {
  const catalog = {
    revision: "environment",
    default: "default",
    models: [
      {
        ...model,
        key: "default",
        provider: "project",
        resolved_provider: "alibaba",
        reasoning_efforts: {},
        supported_efforts: [],
      },
    ],
    providers,
  };
  vi.mocked(platformRequest).mockResolvedValue(catalog);
  const client = renderSettings();
  await screen.findByRole("button", { name: "编辑 Test" });
  expect(screen.getByText(/阿里云百炼/)).toBeTruthy();
  expect(screen.getByText(/已隐藏选项，使用模型默认设置/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "编辑 Test" }));
  expect(screen.getByLabelText("模型所属厂商")).toHaveProperty(
    "value",
    "project",
  );
  fireEvent.click(screen.getByRole("button", { name: "保存模型" }));
  await screen.findByText(/模型已保存/);
  const payload = vi
    .mocked(platformRequest)
    .mock.calls.find(([, method]) => method === "PUT")?.[2];
  expect(payload).toMatchObject({ provider: "project", api_key: "" });
  expect(payload).not.toHaveProperty("resolved_provider");
  client.clear();
});

test("saving disabled search clears the draft credentials and displays the inactive status", async () => {
  let catalog = searchCatalog;
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") {
      catalog = {
        ...catalog,
        search: {
          ...search,
          enabled: false,
          has_key: false,
          base_url: "",
          model: "",
          revision: "r2",
          status: "未启用",
        },
      };
      return catalog.search;
    }
    return catalog;
  });
  const client = renderSettings();
  fireEvent.click(await screen.findByRole("button", { name: "配置搜索" }));
  fireEvent.change(screen.getByLabelText("搜索 API 密钥"), {
    target: { value: "draft-key" },
  });
  fireEvent.click(screen.getByLabelText("启用网页搜索"));
  expect(screen.queryByLabelText("搜索 API 密钥")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "保存搜索设置" }));
  await screen.findByText("未启用");
  expect(screen.getByText("管理后台")).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledWith("/settings/search", "PUT", {
    enabled: false,
    api: "anthropic-messages",
    base_url: "",
    model: "",
    api_key: "",
    revision: "environment",
  });
  client.clear();
});
