// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { TaskActions } from "./TaskActions";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
const task: components["schemas"]["TaskActions"] = {
  parent_id: "root",
  task_id: "child-task",
  name: "研究",
  actions: [
    {
      kind: "question",
      shared: false,
      deadline: Date.now() + 60000,
      pause_id: "batch-a",
      call_id: "question-1",
      questions: [
        {
          id: "language",
          question: "语言",
          multi_select: false,
          options: [{ label: "中文" }, { label: "英文" }],
        },
      ],
    },
    {
      kind: "question",
      shared: false,
      deadline: Date.now() + 60000,
      pause_id: "batch-a",
      call_id: "question-2",
      questions: [
        { id: "scope", question: "范围", options: [], multi_select: false },
      ],
    },
  ],
};
test("answers bind to child task and batch; failure preserves input and independent forms", async () => {
  vi.mocked(platformRequest).mockRejectedValueOnce(new Error("稍后重试"));
  render(<TaskActions groups={[task]} readOnly={false} />);
  const cards = screen.getAllByLabelText("等待你的回答");
  fireEvent.click(within(cards[0]).getByRole("radio", { name: "中文" }));
  fireEvent.click(within(cards[0]).getByRole("button", { name: "提交回答" }));
  await waitFor(() =>
    expect(screen.getByRole("alert").textContent).toContain("稍后重试"),
  );
  expect(platformRequest).toHaveBeenCalledWith(
    "/tasks/child-task/answers",
    "POST",
    {
      pause_id: "batch-a",
      call_id: "question-1",
      answer: {
        kind: "question",
        share_answer: false,
        answers: [{ id: "language", selected: ["中文"], custom: undefined }],
      },
    },
  );
  expect(
    (screen.getByRole("radio", { name: "中文" }) as HTMLInputElement).checked,
  ).toBe(true);
  fireEvent.change(within(cards[1]).getByRole("textbox"), {
    target: { value: "全部" },
  });
  expect(
    (within(cards[1]).getByRole("button") as HTMLButtonElement).disabled,
  ).toBe(false);
});
test("read-only question inputs and submit are disabled", () => {
  render(<TaskActions groups={[task]} readOnly />);
  expect(screen.getAllByText("当前仅供查看，不能提交。")).toHaveLength(2);
  expect(
    (
      screen.getAllByRole("button", {
        name: "提交回答",
      })[0] as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(
    screen.getByRole("radio", { name: "中文" }).closest("fieldset")?.disabled,
  ).toBe(true);
});

test("sharing a reply requires an explicit choice per question card", async () => {
  const shared = {
    ...task,
    actions: task.actions.map((action) => ({ ...action, shared: true })),
  };
  render(<TaskActions groups={[shared]} readOnly={false} />);
  const [first, second] = screen.getAllByLabelText("等待你的回答");
  for (const form of [first, second]) {
    const ui = within(form);
    expect(ui.getByText(/上级任务/)).toBeTruthy();
    const optIn = ui.getByRole("checkbox", { name: /允许其他协作者/ });
    expect((optIn as HTMLInputElement).checked).toBe(false);
    if (form === first) fireEvent.click(optIn);
    fireEvent.change(ui.getByRole("textbox"), { target: { value: "答复" } });
    fireEvent.click(ui.getByRole("button", { name: "提交回答" }));
    await within(form.parentElement!).findByText("回答已提交，等待任务更新。");
  }
  expect(
    vi.mocked(platformRequest).mock.calls.map(([, , body]) => body),
  ).toEqual(
    [true, false].map((share_answer) =>
      expect.objectContaining({
        answer: expect.objectContaining({ kind: "question", share_answer }),
      }),
    ),
  );
});

test("owner can review the actual report without authorizing any tool", async () => {
  vi.mocked(platformRequest).mockResolvedValue({});
  render(
    <TaskActions
      readOnly={false}
      groups={[
        {
          ...task,
          actions: [
            {
              kind: "workflow_review",
              pause_id: "pause",
              call_id: "human/review",
              deadline: Date.now() + 60000,
              title: "核对申请",
              instruction: "核实金额",
              report: "预算 12000 元",
              context: { risk: "单价未核实", amount: 12000 },
            },
          ],
        },
      ]}
    />,
  );
  expect(screen.getByText("预算 12000 元")).toBeTruthy();
  expect(screen.getByText("单价未核实")).toBeTruthy();
  expect(screen.getByText("12000")).toBeTruthy();
  expect(screen.getByText("amount")).toBeTruthy();
  expect(screen.queryByText(/申请金额（元）/)).toBeNull();
  expect(screen.queryByText(/MCP 工具/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "通过复核" }));
  await waitFor(() =>
    expect(platformRequest).toHaveBeenCalledWith(
      "/tasks/child-task/answers",
      "POST",
      {
        call_id: "human/review",
        pause_id: "pause",
        answer: { kind: "approval", approved: true },
      },
    ),
  );
});
