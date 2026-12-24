// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TooltipProvider } from "@/components/ui/tooltip";
import { DraftChat } from "./DraftChat";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

test("new chat opens directly on an empty composer without starter prompts", () => {
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const query = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  query.setQueryData(["model"], {
    default_model: "fast",
    models: [{ id: "fast", name: "Fast", efforts: [] }],
  });
  query.setQueryData(["capabilities", "new"], { skills: [] });
  const started = vi.fn();
  render(
    <QueryClientProvider client={query}>
      <TooltipProvider>
        <DraftChat ownerId="alice" onBusyChange={vi.fn()} onStarted={started} />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  expect(
    screen.getByRole("heading", { name: /你好，我是.*你的工作助手/ }),
  ).toBeVisible();
  expect(screen.getByText(/智能体库选择或创建/)).toBeVisible();
  expect(screen.getByRole("textbox", { name: "消息内容" })).toBeVisible();
  expect(
    screen.queryByRole("button", {
      name: /分析问题|梳理文件|制定计划|对比数据/,
    }),
  ).toBeNull();
  expect(started).not.toHaveBeenCalled();
  query.clear();
});
