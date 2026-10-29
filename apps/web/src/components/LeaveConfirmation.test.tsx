// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import {
  requestNavigation,
  useLeaveConfirmation,
  useUnsavedChanges,
} from "@/lib/unsavedChanges";
import { LeaveConfirmation } from "./LeaveConfirmation";
afterEach(() => {
  cleanup();
  useLeaveConfirmation.getState().setPending(null);
});
function Editor({ leave }: { leave: () => void }) {
  const [text, setText] = useState("");
  useUnsavedChanges(!!text);
  return (
    <>
      <input
        aria-label="内容"
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <button onClick={() => requestNavigation(leave)}>返回</button>
      <LeaveConfirmation />
    </>
  );
}
test("navigation has no side effects before discard, and cancel retains editing", () => {
  const leave = vi.fn();
  render(<Editor leave={leave} />);
  fireEvent.change(screen.getByLabelText("内容"), {
    target: { value: "未保存的内容" },
  });
  fireEvent.click(screen.getByText("返回"));
  expect(leave).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText("继续编辑"));
  expect(screen.getByDisplayValue("未保存的内容")).toBeTruthy();
  fireEvent.click(screen.getByText("返回"));
  fireEvent.click(screen.getByText("放弃修改并离开"));
  expect(leave).toHaveBeenCalledTimes(1);
});
test("clean forms and unmounted editors do not block navigation", () => {
  const leave = vi.fn();
  const view = render(<Editor leave={leave} />);
  fireEvent.click(screen.getByText("返回"));
  expect(leave).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByLabelText("内容"), {
    target: { value: "draft" },
  });
  view.unmount();
  requestNavigation(leave);
  expect(leave).toHaveBeenCalledTimes(2);
});
