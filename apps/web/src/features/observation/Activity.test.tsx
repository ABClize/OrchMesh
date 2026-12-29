// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { QuestionDrafts } from "../chat/QuestionCard";
import {
  ActivityMenu,
  BackgroundQuestions,
  ReportReadMarker,
} from "./Activity";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(cleanup);

const job = {
  conversation_id: "quotes",
  task_id: "a",
  name: "报价助手",
  title: "采购预算",
  prompt: "查运费",
  status: "waiting",
  background: true,
  created_at: "2026-12-29T09:00:00Z",
  pending_actions: [
    {
      task_id: "a-child",
      name: "地址助手",
      parent_id: "a",
      actions: [
        {
          kind: "question",
          call_id: "ask",
          pause_id: "pause",
          deadline: Date.now() + 120000,
          questions: [
            {
              id: "地区",
              question: "发往哪里？",
              multi_select: false,
              options: [{ label: "华东" }, { label: "华北" }],
            },
          ],
        },
      ],
    },
  ],
};

test("inbox answers a worker's actual child without leaking another conversation's question", async () => {
  const read = vi.mocked(platformRequest);
  read.mockImplementation(async (path) =>
    path === "/activity"
      ? [
          job,
          {
            ...job,
            conversation_id: "stock",
            task_id: "b",
            title: "库存",
            prompt: "核对库存",
            pending_actions: [],
            status: "running",
          },
        ]
      : {},
  );
  const onSelect = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <ActivityMenu ownerId="me" onSelect={onSelect} />
      <BackgroundQuestions ownerId="me" conversationId="stock" />
    </QueryClientProvider>,
  );
  await screen.findByText("1 待处理");
  expect(screen.queryByText("发往哪里？")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /任务/ }));
  await screen.findByText("发往哪里？");
  fireEvent.click(screen.getByText("华东"));
  fireEvent.click(screen.getByRole("button", { name: /提交回答/ }));
  await waitFor(() =>
    expect(read).toHaveBeenCalledWith(
      "/tasks/a-child/answers",
      "POST",
      expect.objectContaining({ call_id: "ask", pause_id: "pause" }),
    ),
  );
  fireEvent.click(screen.getAllByRole("button", { name: "停止任务" })[1]);
  fireEvent.click(screen.getByRole("button", { name: "确认停止" }));
  await waitFor(() =>
    expect(read).toHaveBeenCalledWith("/conversations/stock/stop", "POST", {
      task_id: "b",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: /采购预算/ }));
  expect(onSelect).toHaveBeenCalledWith("quotes", "a");
  client.clear();
});

test("chat keeps questions collapsed, opens one and shares the draft with the inbox", async () => {
  const other = {
    ...job,
    task_id: "b",
    work_title: "排班",
    pending_actions: [
      { ...job.pending_actions[0], task_id: "b", parent_id: null },
    ],
  };
  const client = new QueryClient();
  vi.mocked(platformRequest).mockResolvedValue([
    { ...job, work_title: "补货" },
    other,
  ]);
  render(
    <QueryClientProvider client={client}>
      <QuestionDrafts ownerId="me">
        <ActivityMenu ownerId="me" onSelect={vi.fn()} />
        <BackgroundQuestions ownerId="me" conversationId="quotes" />
      </QuestionDrafts>
    </QueryClientProvider>,
  );
  await screen.findByText("2 项待处理");
  expect(screen.queryByRole("form")).not.toBeInTheDocument();
  const toggle = screen.getByRole("button", { name: /补货/ });
  fireEvent.click(toggle);
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "每包4只" },
  });
  fireEvent.click(screen.getByRole("button", { name: /排班/ }));
  expect(screen.getAllByRole("form")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: /任务/ }));
  expect(await screen.findByDisplayValue("每包4只")).toBeVisible();
  client.clear();
});

test("combined reports get one unread badge even alongside a pending action", async () => {
  const client = new QueryClient();
  const ended = {
    ...job,
    status: "succeeded",
    pending_actions: [],
    result: "**装箱** 6 箱",
    unread_report_id: "combined",
  };
  vi.mocked(platformRequest).mockResolvedValue([
    job,
    { ...ended, task_id: "b" },
    { ...ended, task_id: "c" },
  ]);
  render(
    <QueryClientProvider client={client}>
      <ActivityMenu ownerId="me" onSelect={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("1 未读回报")).toBeVisible();
  expect(screen.getByText("1 待处理")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: /任务/ }));
  expect(await screen.findAllByText("装箱 6 箱")).toHaveLength(2);
  client.clear();
});

test("a report is only marked read when it enters the visible thread", async () => {
  const client = new QueryClient();
  const read = vi.mocked(platformRequest);
  read.mockClear();
  read.mockResolvedValue([]);
  client.setQueryData(
    ["activity", "me"],
    [
      {
        ...job,
        unread_report_id: "report-id",
        status: "succeeded",
        pending_actions: [],
      },
    ],
  );
  let visible: (entries: { isIntersecting: boolean }[]) => void = () => {};
  const disconnect = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(fn: typeof visible) {
        visible = fn;
      }
      observe() {}
      disconnect = disconnect;
    },
  );
  try {
    render(
      <QueryClientProvider client={client}>
        <ReportReadMarker ownerId="me" reportId="report-id" />
      </QueryClientProvider>,
    );
    visible([{ isIntersecting: false }]);
    expect(read).not.toHaveBeenCalled();
    visible([{ isIntersecting: true }]);
    await waitFor(() =>
      expect(read).toHaveBeenCalledWith("/tasks/report-id/report-read", "POST"),
    );
  } finally {
    vi.unstubAllGlobals();
    client.clear();
  }
});

test("closed questions drop private drafts even when resolved from another device", async () => {
  const client = new QueryClient();
  const key = ["activity", "me"];
  vi.mocked(platformRequest).mockResolvedValue([job]);
  render(
    <QueryClientProvider client={client}>
      <QuestionDrafts ownerId="me">
        <ActivityMenu ownerId="me" onSelect={vi.fn()} />
        <BackgroundQuestions ownerId="me" conversationId="quotes" />
      </QuestionDrafts>
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /查运费/ }));
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "私人草稿" },
  });
  client.setQueryData(key, []);
  await waitFor(() => expect(screen.queryByRole("form")).toBeNull());
  // Even a stale copy of the same card cannot bring the draft back.
  client.setQueryData(key, [job]);
  expect(await screen.findByRole("textbox")).toHaveValue("");
  client.clear();
});
