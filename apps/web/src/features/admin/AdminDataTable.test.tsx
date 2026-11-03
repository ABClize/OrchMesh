// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AdminDataTable, type ListSection } from "./AdminDataTable";
import { emptyFilters } from "./ListFilters";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const props = {
  section: "users" as ListSection,
  pending: true,
  failed: false,
  offset: 0,
  filters: emptyFilters,
  onOffset: vi.fn(),
  onFilters: vi.fn(),
  onAgents: vi.fn(),
  onDelete: vi.fn(),
};
const page = {
  total: 1,
  items: [{ id: "record", email: "one@example.com", name: "助手" }],
};
function view(
  overrides: Partial<React.ComponentProps<typeof AdminDataTable>> = {},
) {
  return (
    <TooltipProvider>
      <AdminDataTable {...props} {...overrides} />
    </TooltipProvider>
  );
}

test.each(["users", "agents"] as const)(
  "%s: a fast first response never flashes large skeleton rows or a late loading notice",
  (section) => {
    const mounted = render(view({ section }));
    expect(
      mounted.container.querySelector('[data-slot="skeleton"]'),
    ).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText("没有符合条件的记录。")).toBeNull();
    act(() => vi.advanceTimersByTime(100));
    mounted.rerender(view({ section, pending: false, page }));
    act(() => vi.advanceTimersByTime(1000));
    expect(
      screen.getByText(section === "users" ? "one@example.com" : "助手"),
    ).toBeVisible();
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "false");
  },
);

test.each(["users", "agents"] as const)(
  "%s: a slow first response shows one quiet loading row and preserves the header",
  (section) => {
    const mounted = render(view({ section }));
    const header = screen.getAllByRole("columnheader")[0];
    expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "true");
    expect(screen.queryByRole("status")).toBeNull();
    act(() => vi.advanceTimersByTime(200));
    expect(screen.getByRole("status")).toHaveTextContent("正在加载…");
    expect(screen.getAllByRole("row")).toHaveLength(2);
    mounted.rerender(view({ section, pending: false, page }));
    expect(screen.getAllByRole("columnheader")[0]).toBe(header);
    expect(screen.queryByRole("status")).toBeNull();
  },
);

test("a completed request cancels its notice timer before the next loading cycle", () => {
  const mounted = render(view());
  act(() => vi.advanceTimersByTime(100));
  mounted.rerender(view({ pending: false, page }));
  mounted.rerender(view());
  act(() => vi.advanceTimersByTime(100));
  expect(screen.queryByRole("status")).toBeNull();
  act(() => vi.advanceTimersByTime(100));
  expect(screen.getByRole("status")).toHaveTextContent("正在加载…");
});

test("a failed first request ends loading without showing a false empty result", () => {
  const mounted = render(view());
  act(() => vi.advanceTimersByTime(200));
  mounted.rerender(view({ pending: false, failed: true }));
  expect(screen.getByText("查询失败，请重试。")).toBeVisible();
  expect(screen.queryByText("没有符合条件的记录。")).toBeNull();
  expect(screen.queryByRole("status")).toBeNull();
  expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "false");
});
