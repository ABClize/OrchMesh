// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { PageErrorBoundary } from "./PageErrorBoundary";
test("a failed page import shows an actionable fallback instead of a blank screen", () => {
  const error = vi.spyOn(console, "error").mockImplementation(() => {});
  function FailedPage(): never {
    throw new Error("Failed to fetch dynamically imported module");
  }
  try {
    render(
      <PageErrorBoundary>
        <FailedPage />
      </PageErrorBoundary>,
    );
    expect(screen.getByRole("alert").textContent).toContain("页面加载失败");
    expect(screen.getByRole("button", { name: "刷新页面" })).toBeTruthy();
  } finally {
    cleanup();
    error.mockRestore();
  }
});
