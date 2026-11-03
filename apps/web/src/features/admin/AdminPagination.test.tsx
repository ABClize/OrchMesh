// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AdminPagination } from "./AdminPagination";

afterEach(cleanup);

test("compact pagination keeps counts and hides controls only on a single valid page", () => {
  const onOffset = vi.fn();
  const props = {
    total: 2,
    count: 2,
    offset: 0,
    pending: false,
    failed: false,
    onOffset,
    compact: true,
  };
  const view = render(<AdminPagination {...props} />);
  expect(screen.getByLabelText("记录分页")).toHaveTextContent(
    "第 1/1 页 · 1–2 条，共 2 条",
  );
  expect(screen.queryByRole("button")).toBeNull();
  view.rerender(<AdminPagination {...props} total={51} count={50} />);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  expect(onOffset).toHaveBeenLastCalledWith(50);
  view.rerender(
    <AdminPagination {...props} total={50} count={0} offset={50} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  expect(onOffset).toHaveBeenLastCalledWith(0);
});

test("default pagination retains existing single-page controls", () => {
  render(
    <AdminPagination
      total={2}
      count={2}
      offset={0}
      pending={false}
      failed={false}
      onOffset={vi.fn()}
    />,
  );
  expect(screen.getAllByRole("button")).toHaveLength(4);
  expect(screen.getByRole("button", { name: "下一页" })).toBeDisabled();
});
