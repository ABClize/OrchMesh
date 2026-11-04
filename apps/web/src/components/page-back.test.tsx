// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PageBack, PageBackButton, PageBackProvider } from "./page-back";
import { LeaveConfirmation } from "./LeaveConfirmation";
import {
  requestNavigation,
  useLeaveConfirmation,
  useUnsavedChanges,
} from "@/lib/unsavedChanges";

afterEach(() => {
  cleanup();
  useLeaveConfirmation.setState({ pending: null });
});

test("one header arrow follows the active detail and restores page navigation on exit", () => {
  const fallback = vi.fn();
  const first = vi.fn();
  const updated = vi.fn();
  function Page({
    disabled,
    detail = true,
  }: {
    disabled?: boolean;
    detail?: boolean;
  }) {
    return (
      <PageBackProvider>
        <PageBackButton onFallback={fallback} />
        {detail && (
          <PageBack disabled={disabled} onClick={disabled ? first : updated}>
            返回详情列表
          </PageBack>
        )}
      </PageBackProvider>
    );
  }
  const view = render(<Page disabled />);
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(screen.getByRole("button", { name: "返回详情列表" })).toBeDisabled();
  expect(screen.queryByText("返回详情列表")).toBeNull();
  view.rerender(<Page />);
  fireEvent.click(screen.getByRole("button", { name: "返回详情列表" }));
  expect(updated).toHaveBeenCalledOnce();
  expect(first).not.toHaveBeenCalled();
  view.rerender(<Page detail={false} />);
  fireEvent.click(screen.getByRole("button", { name: "返回" }));
  expect(fallback).toHaveBeenCalledOnce();
});

test("the shared header keeps unsaved-edit confirmation before leaving a detail", () => {
  const leave = vi.fn();
  const fallback = vi.fn();
  function Detail() {
    useUnsavedChanges(true);
    return (
      <PageBack onClick={() => requestNavigation(leave)}>返回技能库</PageBack>
    );
  }
  render(
    <PageBackProvider>
      <PageBackButton onFallback={fallback} />
      <Detail />
      <LeaveConfirmation />
    </PageBackProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: "返回技能库" }));
  expect(screen.getByRole("dialog")).toBeVisible();
  expect(leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "返回技能库" }));
  fireEvent.click(screen.getByRole("button", { name: "放弃修改并离开" }));
  expect(leave).toHaveBeenCalledOnce();
  expect(fallback).not.toHaveBeenCalled();
});
