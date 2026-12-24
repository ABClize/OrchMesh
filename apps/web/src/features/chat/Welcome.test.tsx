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
import { TooltipProvider } from "@/components/ui/tooltip";
import { DraftChat } from "./DraftChat";
import { Welcome } from "./Welcome";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

test.each([
  ["梳理文件", /本次附件.*提醒我/],
  ["分析问题", /原因.*验证/],
  ["制定计划", /步骤.*完成标准/],
] as const)(
  "%s prepares an editable request without sending it",
  async (name, expected) => {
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
          <DraftChat
            ownerId="alice"
            onBusyChange={vi.fn()}
            onStarted={started}
          />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name }));
    const input = screen.getByRole("textbox", { name: "消息内容" });
    await waitFor(() => expect(input).toHaveTextContent(expected));
    expect(started).not.toHaveBeenCalled();
  },
);

test("a new user can start with the default assistant or create a specialist", () => {
  render(<Welcome />);
  expect(screen.getByText(/默认助手/)).toHaveTextContent(/智能体库.*创建/);
});
