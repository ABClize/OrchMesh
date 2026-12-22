// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { DeleteAgentDialog } from "./DeleteAgentDialog";
import { platformRequest } from "@/lib/platform";
import type { Agent } from "./catalog";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const agent: Agent = {
  id: "sample",
  name: "销售助手",
  published_version: null,
  has_unpublished_changes: true,
  draft_error: null,
  revision: 4,
  candidate_version: "candidate-1",
  description: "",
  draft: { name: "销售助手", description: "", instructions: "分析销售" },
};
function page() {
  const onDeleted = vi.fn(),
    onClose = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DeleteAgentDialog
        agent={agent}
        onClose={onClose}
        onDeleted={onDeleted}
      />
    </QueryClientProvider>,
  );
  return { onDeleted, onClose };
}
test("cancel never deletes; failed deletion stays open and can retry", async () => {
  vi.mocked(platformRequest)
    .mockRejectedValueOnce(new Error("删除失败，请重试"))
    .mockResolvedValueOnce({ status: "archived" });
  const { onDeleted, onClose } = page();
  expect(screen.getByText(/编号 sample/)).toBeTruthy();
  expect(platformRequest).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(onClose).toHaveBeenCalledOnce();
  expect(platformRequest).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.getByText("删除失败，请重试")).toBeTruthy();
  expect(onDeleted).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await vi.waitFor(() => expect(onDeleted).toHaveBeenCalledOnce());
  expect(platformRequest).toHaveBeenLastCalledWith(
    "/agents/sample?expected_revision=4",
    "DELETE",
  );
});
