// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ContextEditor } from "./ContextEditor";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";
import { useLeaveConfirmation } from "@/lib/unsavedChanges";

const row = {
  id: "item",
  title: "Original title",
  content: "Original content",
  enabled: true,
  agent_id: null,
};
afterEach(() => {
  cleanup();
  useLeaveConfirmation.setState({ pending: null });
});

test.each(["knowledge", "memory"] as const)(
  "%s refresh does not turn an untouched editor into unsaved changes",
  (kind) => {
    const onSaved = vi.fn();
    const view = (item: typeof row) => (
      <>
        <ContextEditor kind={kind} row={item} onSaved={onSaved} />
        <LeaveConfirmation />
      </>
    );
    const { rerender } = render(view(row));
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    rerender(
      view({ ...row, title: "Remote title", content: "Remote content" }),
    );
    expect(screen.getByLabelText("内容")).toHaveValue("Remote content");
    if (kind === "knowledge")
      expect(screen.getByLabelText("标题")).toHaveValue("Remote title");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onSaved).not.toHaveBeenCalled();
  },
);

test.each(["knowledge", "memory"] as const)(
  "%s refresh preserves real edits and reverting clears the leave warning",
  (kind) => {
    const view = (item: typeof row) => (
      <>
        <ContextEditor kind={kind} row={item} onSaved={vi.fn()} />
        <LeaveConfirmation />
      </>
    );
    const { rerender } = render(view(row));
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("内容"), {
      target: { value: "Local content" },
    });
    rerender(view({ ...row, content: "Remote content" }));
    expect(screen.getByLabelText("内容")).toHaveValue("Local content");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(
      screen.getByRole("heading", { name: "有未保存的修改" }),
    ).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
    fireEvent.change(screen.getByLabelText("内容"), {
      target: { value: row.content },
    });
    expect(screen.getByLabelText("内容")).toHaveValue("Remote content");
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  },
);
