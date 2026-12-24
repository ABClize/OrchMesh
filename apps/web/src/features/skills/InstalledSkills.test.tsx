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
import { InstalledSkills } from "./InstalledSkills";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
test("built-in creator skills are visible without removal controls", async () => {
  vi.mocked(platformRequest).mockResolvedValue(
    ["agent-creator", "skill-creator"].map((name) => ({
      id: name,
      name,
      builtin: true,
      enabled: true,
      deleted: false,
      description: "Built in",
      revision: "v1",
      installed_at: "today",
      used_by: [],
    })),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <InstalledSkills onView={vi.fn()} />
    </QueryClientProvider>,
  );
  expect(await screen.findByText("agent-creator")).toBeVisible();
  expect(screen.getByText(/创建或改进技能/)).toBeVisible();
  expect(screen.getAllByText("系统内置")).toHaveLength(2);
  expect(screen.queryByRole("button", { name: "移除" })).toBeNull();
  expect(screen.getAllByRole("button", { name: "查看" })).toHaveLength(2);
});
test("referenced installations explain preserved bindings and retain failed removals for retry", async () => {
  let attempts = 0;
  const skill = {
    id: "public-id",
    name: "Installed proof",
    description: "Public bundle",
    enabled: true,
    deleted: false,
    revision: "v1",
    installed_at: "today",
    used_by: [{ id: "agent", name: "My bound agent" }],
  };
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "DELETE") {
      attempts++;
      if (attempts === 1) throw new Error("移除失败，请重试");
      return {};
    }
    return attempts > 1 ? [] : [skill];
  });
  render(
    <QueryClientProvider
      client={
        new QueryClient({ defaultOptions: { queries: { retry: false } } })
      }
    >
      <InstalledSkills onView={vi.fn()} />
    </QueryClientProvider>,
  );
  const remove = await screen.findByRole("button", { name: "移除" });
  fireEvent.click(remove);
  expect(screen.getByRole("alertdialog")).toHaveTextContent("My bound agent");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() =>
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument(),
  );
  expect(attempts).toBe(0);
  fireEvent.click(remove);
  fireEvent.click(screen.getByRole("button", { name: "确认移除" }));
  expect(await screen.findByText("移除失败，请重试")).toBeVisible();
  expect(screen.getByRole("alertdialog")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "确认移除" }));
  expect(
    await screen.findByText(/已从我的技能移除 Installed proof/),
  ).toBeVisible();
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
});
