// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { AgentRelations } from "./AgentRelations";
import { relationFixture } from "./graphLayout.fixtures";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test.each([false, true])(
  "a %s complex map fits the panel and can return from zoom without losing relationships",
  (complex) => {
    let resized:
      | ((
          entries: { contentRect: { width: number; height: number } }[],
        ) => void)
      | undefined;
    const disconnected = vi.fn();
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(callback: typeof resized) {
          resized = callback;
        }
        observe() {
          resized!([{ contentRect: { width: 620, height: 440 } }]);
        }
        disconnect = disconnected;
      },
    );
    const { container, unmount } = render(
      <AgentRelations
        graph={relationFixture(complex)}
        selected={null}
        onSelect={vi.fn()}
      />,
    );
    const count = () => container.querySelectorAll(".relation-map-node").length;
    expect(count()).toBe(complex ? 8 : 7);
    const fit = screen.getByRole("button", { name: "适合窗口" });
    const bounds = () =>
      container.querySelector<HTMLElement>(".diagram-viewport-scaled")!;
    expect(parseFloat(bounds().style.width)).toBeLessThanOrEqual(620);
    expect(parseFloat(bounds().style.height)).toBeLessThanOrEqual(440);
    const fitted = bounds().style.width;
    fireEvent.click(screen.getByRole("button", { name: "放大关系图" }));
    expect(parseFloat(bounds().style.width)).toBeGreaterThan(
      parseFloat(fitted),
    );
    fireEvent.click(screen.getByRole("button", { name: "原始大小" }));
    expect(parseFloat(bounds().style.width)).toBeGreaterThan(620);
    fireEvent.click(fit);
    expect(bounds().style.width).toBe(fitted);
    act(() => resized!([{ contentRect: { width: 360, height: 320 } }]));
    expect(parseFloat(bounds().style.width)).toBeLessThanOrEqual(360);
    expect(parseFloat(bounds().style.height)).toBeLessThanOrEqual(320);
    expect(count()).toBe(complex ? 8 : 7);
    unmount();
    expect(disconnected).toHaveBeenCalledOnce();
  },
);
