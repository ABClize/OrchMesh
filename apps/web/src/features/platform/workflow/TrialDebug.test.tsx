// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, test, expect, vi } from "vitest";
import {
  fireEvent,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import type { components } from "@/lib/api-schema";
import type { Draft, Trial } from "./documents";
import Studio from "./Studio";
import { exampleGraph } from "./workflowFixtures";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

const draft: Draft = {
  id: "price",
  name: "核算",
  description: "",
  revision: 1,
  candidate_id: "v1",
  current_version: null,
  updated_at: "",
  archived: false,
  graph: {
    name: "核算",
    description: "",
    nodes: [
      {
        operation: "input",
        id: "input",
        name: "库存",
        x: 0,
        y: 0,
        inputs: { stock: "integer", reserved: "integer" },
        fields: {},
      },
      {
        operation: "math",
        id: "balance",
        name: "余量",
        x: 320,
        y: 0,
        operator: "-",
        fields: { a: "input.stock", b: "input.reserved" },
      },
      {
        operation: "math",
        id: "check",
        name: "复核",
        x: 640,
        y: 0,
        operator: "+",
        fields: { a: "balance.result", b: "input.reserved" },
      },
      {
        operation: "output",
        id: "output",
        name: "交付",
        x: 960,
        y: 0,
        fields: { count: "check.result" },
      },
    ],
  },
};
const trial: Trial = {
  current_format: true,
  id: "proof-01",
  conversation_id: "conv",
  candidate_id: "v1",
  created_at: "2026-12-29T02:30:00Z",
  scope: "whole",
  target: null,
  status: "succeeded",
  inputs: { stock: 6, reserved: 6 },
  result: "count · 6",
};
type Step = components["schemas"]["WorkflowStep"];
const source = {
  id: "input",
  name: "库存",
  status: "succeeded",
  output: { stock: 6, reserved: 6 },
  private_to_caller: false,
};
const balance = {
  id: "balance",
  name: "余量",
  status: "succeeded",
  output: { result: 0 },
  inputs: { a: 6, b: 6 },
  private_to_caller: false,
};
const click = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
function launch(
  steps: Step[],
  responses: Record<string, unknown> = {},
  current: Trial = trial,
  initial: Draft = draft,
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
) {
  const run = steps.some((s) => s.status === "failed")
    ? { ...current, status: "failed", result: null }
    : current;
  vi.stubGlobal("innerWidth", 580);
  const request = vi
    .mocked(platformRequest)
    .mockImplementation(async (path, method, body) => {
      if (path.endsWith("/publish"))
        return { ...initial, current_version: initial.candidate_id };
      if (path === "/tasks/proof-01")
        return { id: run.id, status: run.status, workflow_steps: steps };
      if (method !== "POST" && Object.hasOwn(responses, path))
        return responses[path];
      if (method === "PUT")
        return {
          ...draft,
          ...(body as object),
          candidate_id: "v2",
          revision: 2,
        };
      if (path.endsWith("/trials"))
        return method === "POST"
          ? { ...trial, ...(body as object), id: "next" }
          : [run];
      if (path.endsWith("/resources"))
        return { agents: [], skills: [], tools: {} };
      return [];
    });
  render(
    <QueryClientProvider client={client}>
      <Studio initial={initial} agents={[]} onExit={vi.fn()} />
    </QueryClientProvider>,
  );
  click("运行日志");
  return request;
}

test("freeze both upstream outputs for one step, then release one and enter its value by hand", async () => {
  const request = launch([source, balance]);
  const panel = () => within(screen.getByLabelText("试运行与日志"));
  fireEvent.click(await panel().findByText("库存"));
  click("用 库存 的结果测试后续步骤");
  fireEvent.click(panel().getByText("余量"));
  click("用 余量 的结果测试后续步骤");
  click("配置 复核");
  click("只试这一步");
  expect(panel().getByLabelText("左值")).toHaveValue(0);
  expect(panel().getByLabelText("右值")).toHaveValue(6);
  expect(panel().getAllByText(/proof-01/).length).toBeGreaterThan(0);
  click("取消使用 库存");
  expect(panel().getByLabelText("右值")).toHaveValue(null);
  fireEvent.change(panel().getByLabelText("右值"), { target: { value: "3" } });
  click("开始试跑");
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/price/trials",
      "POST",
      expect.objectContaining({
        target: "check",
        scope: "only",
        inputs: { a: 0, b: 3 },
      }),
    ),
  );
  expect(request.mock.calls.filter(([, m]) => m === "POST")).toHaveLength(1);
});

test("replay only fills editable fields and never replaces the manual value beneath a frozen field", async () => {
  launch([
    balance,
    { ...balance, id: "check", name: "复核", inputs: { a: 3, b: 7 } },
  ]);
  fireEvent.click(
    await within(screen.getByLabelText("试运行与日志")).findByText("余量"),
  );
  click("用 余量 的结果测试后续步骤");
  click("配置 复核");
  click("只试这一步");
  click("用上次输入填入可编辑项");
  expect(screen.getByLabelText("左值")).toHaveValue(0);
  expect(screen.getByLabelText("右值")).toHaveValue(7);
  click("取消使用 余量");
  expect(screen.getByLabelText("左值")).toHaveValue(null);
});

test("private answers can be inspected but never frozen or replayed through another node", async () => {
  launch([{ ...balance, private_to_caller: true }]);
  fireEvent.click(
    await within(screen.getByLabelText("试运行与日志")).findByText("余量"),
  );
  expect(
    screen.queryByRole("button", { name: "用 余量 的结果测试后续步骤" }),
  ).toBeNull();
  expect(screen.getByText(/私有答复/)).toBeVisible();
  click("配置 余量");
  click("只试这一步");
  expect(
    screen.queryByRole("button", { name: "填入所选试跑的节点输入" }),
  ).toBeNull();
});
test("a failed step shows its duration and opens the inspector with its actual inputs", async () => {
  launch([
    {
      ...balance,
      status: "failed",
      error: "库存不足",
      started_at: "2026-12-29T02:30:00Z",
      finished_at: "2026-12-29T02:30:01.250Z",
      output: null,
    },
  ]);
  const panel = within(screen.getByLabelText("试运行与日志"));
  const locate = await panel.findByRole("button", {
    name: "定位失败节点 余量",
  });
  expect(panel.getByText("1.3 s")).toBeVisible();
  expect(panel.getByText("库存不足")).toBeVisible();
  fireEvent.click(locate);
  const inspector = within(screen.getByLabelText("节点配置"));
  expect(inspector.getByText("实际输入")).toBeVisible();
  expect(inspector.getByText("库存不足")).toBeVisible();
  expect(inspector.getByText("1.3 s")).toBeVisible();
  click("只试这一步");
  click("填入所选试跑的节点输入");
  expect(screen.getByLabelText("左值")).toHaveValue(6);
});

test("inspects a nested workflow and its agent task on demand, without using child data in this workflow", async () => {
  const request = launch([{ ...balance, task_id: "child-flow" }], {
    "/tasks/child-flow": {
      workflow_id: "sub",
      status: "succeeded",
      workflow_steps: [{ ...source, name: "复查库存", task_id: "child-agent" }],
    },
    "/tasks/child-agent": {
      status: "succeeded",
      workflow_skills: [{ name: "复盘", revision: "0123456789", read: true }],
      messages: [
        {
          role: "assistant",
          content: [
            { type: "toolCall", id: "one", name: "mcp__warehouse__lookup" },
            { type: "toolCall", id: "two", name: "mcp__warehouse__stock" },
          ],
        },
        { role: "toolResult", toolCallId: "one", isError: false },
      ],
      result: "复查完毕",
    },
  });
  const panel = within(screen.getByLabelText("试运行与日志"));
  const item = await panel.findByText("余量");
  expect(
    request.mock.calls.some(([path]) => path === "/tasks/child-flow"),
  ).toBe(false);
  fireEvent.click(item);
  const child = await panel.findByText("复查库存");
  expect(panel.getByText(/子工作流 · 已完成/)).toBeVisible();
  expect(
    request.mock.calls.some(([path]) => path === "/tasks/child-agent"),
  ).toBe(false);
  fireEvent.click(child);
  expect(await panel.findByText("复查完毕")).toBeVisible();
  expect(panel.getByText(/已读取 SKILL.md/)).toBeVisible();
  expect(panel.getByText(/warehouse · lookup · 已收到回执/)).toBeVisible();
  expect(panel.getByText(/warehouse · stock · 未见回执/)).toBeVisible();
  expect(
    panel.queryByRole("button", { name: "用 复查库存 的结果测试后续步骤" }),
  ).toBeNull();
  expect(panel.getAllByRole("button", { name: "检查节点" })).toHaveLength(1);
});
test("running to a step and running the full graph use real inputs, and edits retire old frozen data", async () => {
  const request = launch([{ ...source, output: { stock: 15, reserved: 1 } }]);
  const panel = () => within(screen.getByLabelText("试运行与日志"));
  fireEvent.click(await panel().findByText("库存"));
  click("用 库存 的结果测试后续步骤");
  click("运行到 复核");
  expect(panel().getByText(/本次不使用已选样例/)).toBeVisible();
  expect(panel().getByLabelText("reserved")).toHaveValue(null);
  click("试运行");
  expect(panel().getByLabelText("reserved")).toHaveValue(6);
  expect(panel().getByLabelText("reserved")).not.toHaveAttribute("readonly");
  click("编辑工作流信息");
  fireEvent.change(screen.getByLabelText("名称"), {
    target: { value: "核算修订版" },
  });
  click("应用");
  click("保存草稿");
  await waitFor(() =>
    expect(request.mock.calls.some(([, m]) => m === "PUT")).toBe(true),
  );
  click("运行日志");
  expect(await panel().findByText(/历史试跑/)).toBeVisible();
  fireEvent.click(panel().getByText("库存"));
  expect(
    panel().queryByRole("button", { name: "用 库存 的结果测试后续步骤" }),
  ).toBeNull();
  click("配置 复核");
  click("只试这一步");
  expect(panel().queryByText(/已选样例/)).toBeNull();
  expect(panel().getByLabelText("右值")).toHaveValue(null);
});

test("freezing a single-step success from the inspector never qualifies it for publication", async () => {
  launch([source], {}, { ...trial, scope: "only", target: "input" });
  const logs = within(screen.getByLabelText("试运行与日志"));
  await logs.findByText("库存");
  click("配置 库存");
  click("用 库存 的结果测试后续步骤");
  click("发布");
  expect(await screen.findByText(/没有成功的完整试跑/)).toBeVisible();
});

test("a previous format stays in trial history but is not offered as proof", async () => {
  launch([source], {}, { ...trial, current_format: false });
  const logs = within(screen.getByLabelText("试运行与日志"));
  await logs.findByText("库存");
  click("发布");
  expect(await screen.findByText(/没有成功的完整试跑/)).toBeVisible();
  expect(screen.queryByLabelText("选择成功的完整试跑")).toBeNull();
});

test("does not offer to freeze the workflow's final delivery", async () => {
  launch([{ ...balance, id: "output", name: "交付" }]);
  fireEvent.click(
    await within(screen.getByLabelText("试运行与日志")).findByText("交付"),
  );
  expect(
    screen.queryByRole("button", { name: "用 交付 的结果测试后续步骤" }),
  ).toBeNull();
});

test("subflow trials warn about possible calls, frozen false travels intact to the next node", async () => {
  const initial: Draft = {
    ...draft,
    graph: {
      ...draft.graph,
      nodes: [
        draft.graph.nodes[0],
        {
          ...draft.graph.nodes[1],
          operation: "subflow",
          fields: { stock: "input.stock" },
          subflow: {
            workflow_id: "recheck",
            version_id: "verified",
            name: "复查子流程",
            inputs: { stock: "integer" },
            outputs: { active: "boolean" },
          },
        },
        { ...draft.graph.nodes[3], fields: { send: "balance.active" } },
      ],
    },
  };
  const request = launch(
    [{ ...balance, output: { active: false } }],
    {},
    trial,
    initial,
  );
  fireEvent.click(
    await within(screen.getByLabelText("试运行与日志")).findByText("余量"),
  );
  click("用 余量 的结果测试后续步骤");
  click("配置 余量");
  click("只试这一步");
  expect(screen.getByText(/可能调用智能体或 MCP/)).toBeVisible();
  click("配置 交付");
  click("只试这一步");
  expect(screen.queryByText(/可能调用智能体或 MCP/)).toBeNull();
  const value = screen.getByLabelText("send");
  expect(value).toHaveValue("false");
  expect(value).toBeDisabled();
  click("开始试跑");
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/price/trials",
      "POST",
      expect.objectContaining({ inputs: { send: false } }),
    ),
  );
});

test("frozen results from opposite branches cannot be mixed in one merge trial", async () => {
  const second = { ...trial, id: "proof-02" };
  const request = launch(
    [{ ...source, id: "full", name: "整箱说明", output: { advice: "整箱" } }],
    {
      "/workflows/drafts/price/trials": [trial, second],
      "/tasks/proof-02": {
        ...second,
        workflow_steps: [
          {
            ...source,
            id: "packaging",
            name: "包装建议",
            output: { advice: "补充填充物" },
          },
        ],
      },
    },
    trial,
    { ...draft, graph: exampleGraph("shipping") },
  );
  const panel = () => within(screen.getByLabelText("试运行与日志"));
  fireEvent.click(await panel().findByText("整箱说明"));
  click("用 整箱说明 的结果测试后续步骤");
  fireEvent.change(panel().getByLabelText("查看试跑"), {
    target: { value: second.id },
  });
  fireEvent.click(await panel().findByText("包装建议"));
  click("用 包装建议 的结果测试后续步骤");
  click("配置 汇合分支");
  click("只试这一步");
  expect(panel().getByText(/两条分支都有样例/)).toBeVisible();
  expect(panel().getByRole("button", { name: "开始试跑" })).toBeDisabled();
  click("取消使用 整箱说明");
  expect(panel().getByLabelText("是")).toHaveValue("补充填充物");
  expect(panel().getByLabelText("否")).toHaveValue("");
  click("开始试跑");
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/price/trials",
      "POST",
      expect.objectContaining({ inputs: { yes: "补充填充物" } }),
    ),
  );
});

test("publishing refetches just-finished trials and keeps the reviewed result fixed", async () => {
  const current = {
    ...trial,
    id: "proof-02",
    inputs: { stock: 10, reserved: 3 },
    result: "count · 10",
  };
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const responses: Record<string, unknown> = {
    "/workflows/drafts/price/trials": [trial],
    "/tasks/proof-02": {
      id: current.id,
      status: "succeeded",
      workflow_steps: [{ ...balance, status: "skipped" }],
    },
  };
  const request = launch([source], responses, trial, draft, client);
  const logs = screen.getByLabelText("试运行与日志");
  await within(logs).findByText("库存");
  responses["/workflows/drafts/price/trials"] = [current, trial];
  click("发布");
  const dialog = within(
    await screen.findByRole("dialog", { name: "确认发布" }),
  );
  const proof = await dialog.findByLabelText("选择成功的完整试跑");
  expect(proof).toHaveValue("proof-02");
  expect(await dialog.findByText("本次试跑跳过的步骤 · 余量")).toBeVisible();

  const other = { ...current, id: "proof-03", result: "count · 50" };
  client.setQueryData(["workflow-runs", draft.id], [other, current, trial]);
  await waitFor(() =>
    expect(within(logs).getByLabelText("查看试跑")).toHaveValue("proof-03"),
  );
  expect(proof).toHaveValue("proof-02");
  expect(dialog.getByText("count · 10")).toBeVisible();
  await waitFor(() =>
    expect(
      dialog.getByRole("button", { name: "确认发布到我的工作流" }),
    ).toBeEnabled(),
  );
  fireEvent.click(dialog.getByRole("button", { name: "确认发布到我的工作流" }));
  await waitFor(() =>
    expect(request).toHaveBeenCalledWith(
      "/workflows/drafts/price/publish",
      "POST",
      { proof_id: "proof-02", revision: draft.revision },
    ),
  );
});

test("the release opens with the selected eligible run and allows switching proof", async () => {
  const newer = { ...trial, id: "proof-02", result: "count · 12" };
  const fake = {
    "/workflows/drafts/price/trials": [newer, trial],
    "/tasks/proof-02": {
      id: newer.id,
      status: newer.status,
      workflow_steps: [balance],
    },
  };
  launch([source], fake);
  const logs = within(screen.getByLabelText("试运行与日志"));
  const choice = await logs.findByLabelText("查看试跑");
  fireEvent.change(choice, { target: { value: trial.id } });
  await logs.findByText("库存");
  click("发布");
  const dialog = within(
    await screen.findByRole("dialog", { name: "确认发布" }),
  );
  const selection = await dialog.findByLabelText("选择成功的完整试跑");
  expect(selection).toHaveValue("proof-01");
  expect(await dialog.findByText("本次试跑跳过的步骤 · 无")).toBeVisible();
  fireEvent.change(selection, { target: { value: newer.id } });
  expect(await dialog.findByText("count · 12")).toBeVisible();
});

test("a failed refresh does not authorize a cached proof, and retry works", async () => {
  let unavailable = false;
  const request = launch([source], {
    get "/workflows/drafts/price/trials"() {
      if (unavailable) throw new Error("试跑列表暂不可用");
      return [trial];
    },
  });
  await within(screen.getByLabelText("试运行与日志")).findByText("库存");
  unavailable = true;
  click("发布");
  expect(await screen.findByText("试跑列表暂不可用")).toBeVisible();
  expect(screen.queryByRole("dialog", { name: "确认发布" })).toBeNull();
  expect(request.mock.calls.some(([path]) => path.endsWith("/publish"))).toBe(
    false,
  );
  unavailable = false;
  click("发布");
  const dialog = within(
    await screen.findByRole("dialog", { name: "确认发布" }),
  );
  expect(await dialog.findByLabelText("选择成功的完整试跑")).toHaveValue(
    trial.id,
  );
});

test("keeping a result never suggests the producing step will be skipped when retested", async () => {
  launch([source, balance]);
  const panel = () => within(screen.getByLabelText("试运行与日志"));
  fireEvent.click(await panel().findByText("余量"));
  click("用 余量 的结果测试后续步骤");
  click("配置 余量");
  click("只试这一步");
  expect(panel().getByText(/本次不使用已选样例/)).toBeVisible();
  expect(panel().getByText(/会重新执行「余量」/)).toBeVisible();
  click("试运行");
  expect(panel().getByText(/可编辑项默认沿用上次输入/)).toBeVisible();
  expect(panel().getByText(/本次不使用已选样例/)).toBeVisible();
});
