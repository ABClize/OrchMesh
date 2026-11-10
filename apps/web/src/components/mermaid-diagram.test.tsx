// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { MermaidDiagram } from "./mermaid-diagram";
import { renderPeleDiagram } from "./pele-diagram";
import { downloadDiagram } from "./diagram-export";

vi.mock("./pele-diagram", () => ({ renderPeleDiagram: vi.fn() }));
vi.mock("./diagram-export", () => ({ downloadDiagram: vi.fn() }));

let intersect: () => void;
const disconnect = vi.fn();

beforeEach(() => {
  vi.mocked(renderPeleDiagram).mockReset();
  vi.mocked(downloadDiagram).mockReset().mockResolvedValue(undefined);
  disconnect.mockReset();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      constructor(callback: IntersectionObserverCallback) {
        intersect = () =>
          callback(
            [{ isIntersecting: true } as IntersectionObserverEntry],
            this as unknown as IntersectionObserver,
          );
      }
      observe() {}
      disconnect = disconnect;
    },
  );
});

test.each(["svg", "png"] as const)(
  "%s download exports the diagram SVG, not a toolbar icon",
  async (format) => {
    vi.mocked(renderPeleDiagram).mockResolvedValue(
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 257"><text>Actual diagram</text></svg>',
    );
    const view = render(
      <MermaidDiagram code="source" language="mermaid" isIncomplete={false} />,
    );
    act(intersect);
    await waitFor(() =>
      expect(view.queryByText("Actual diagram")).not.toBeNull(),
    );
    const diagram = view
      .getByRole("img", { name: "Mermaid 图表" })
      .querySelector("svg");
    fireEvent.keyDown(view.getByRole("button", { name: "下载图表" }), {
      key: "ArrowDown",
    });
    const item = await view.findByRole("menuitem", {
      name: `下载 ${format.toUpperCase()}`,
    });
    fireEvent.click(item);
    expect(downloadDiagram).toHaveBeenCalledWith("source", diagram, format);
  },
);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("defers the renderer until the complete fence is near the viewport, then reuses SVG in fullscreen", async () => {
  vi.mocked(renderPeleDiagram).mockResolvedValue(
    '<svg xmlns="http://www.w3.org/2000/svg"><text>Complete diagram</text></svg>',
  );
  const view = render(
    <MermaidDiagram code="source" language="mermaid" isIncomplete />,
  );
  expect(renderPeleDiagram).not.toHaveBeenCalled();
  act(intersect);
  expect(disconnect).toHaveBeenCalled();
  expect(renderPeleDiagram).not.toHaveBeenCalled();
  view.rerender(
    <MermaidDiagram code="source" language="mermaid" isIncomplete={false} />,
  );
  await waitFor(() =>
    expect(view.queryByText("Complete diagram")).not.toBeNull(),
  );
  fireEvent.click(view.getByRole("button", { name: "全屏查看" }));
  expect(view.getByRole("dialog", { name: "全屏查看" }).textContent).toContain(
    "Complete diagram",
  );
  expect(renderPeleDiagram).toHaveBeenCalledTimes(1);
});

test("an older async render cannot replace a newer source", async () => {
  let finishOld!: (svg: string) => void;
  vi.mocked(renderPeleDiagram)
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishOld = resolve;
        }),
    )
    .mockResolvedValueOnce(
      '<svg xmlns="http://www.w3.org/2000/svg"><text>New diagram</text></svg>',
    );
  const view = render(
    <MermaidDiagram code="old" language="mermaid" isIncomplete={false} />,
  );
  act(intersect);
  view.rerender(
    <MermaidDiagram code="new" language="mermaid" isIncomplete={false} />,
  );
  await waitFor(() => expect(view.queryByText("New diagram")).not.toBeNull());
  await act(async () =>
    finishOld(
      '<svg xmlns="http://www.w3.org/2000/svg"><text>Old diagram</text></svg>',
    ),
  );
  expect(view.queryByText("Old diagram")).toBeNull();
  expect(view.queryByText("New diagram")).not.toBeNull();
});
