// @vitest-environment jsdom
import { expect, test, vi } from "vitest";
import { serializeDiagram } from "./diagram-export";

test("standalone SVG captures the visible theme without changing the inline diagram", () => {
  const style = document.createElement("style");
  style.textContent =
    ".export-test { --pele-bg: #101010; --pele-fg: #efefef; }";
  document.head.append(style);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "export-test");
  svg.setAttribute("viewBox", "0 0 600 400");
  const label = document.createElementNS(svg.namespaceURI, "text");
  label.textContent = "A < B";
  svg.append(label);
  document.body.append(svg);
  try {
    const exported = new DOMParser().parseFromString(
      serializeDiagram(svg),
      "image/svg+xml",
    );
    expect(exported.documentElement.getAttribute("style") ?? "").not.toContain(
      "--pele-",
    );
    expect(exported.documentElement.getAttribute("viewBox")).toBe(
      "0 0 600 400",
    );
    expect(exported.querySelector("rect")?.getAttribute("fill")).toBe(
      "#101010",
    );
    expect(exported.querySelector("rect")?.getAttribute("width")).toBe("600");
    expect(exported.querySelector("text")?.textContent).toBe("A < B");
    expect(svg.getAttribute("style")).toBeNull();
  } finally {
    svg.remove();
    style.remove();
  }
});

test("SVG exports bake browser-computed paints, fonts, geometry and local marker references", () => {
  const host = document.createElement("div");
  host.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 257"
    style="--pele-bg:#fcfcfc; --_c:var(--pele-accent); color:var(--_c); font-family:var(--pele-font)">
    <defs><marker id="arrow"><path d="M0,0L5,5" /></marker></defs>
    <rect id="task" fill="var(--_c)" stroke="var(--_b)" style="rx:var(--_r)" />
    <text font-weight="var(--_tw)">后端接口</text>
    <path id="edge" d="M0,0L30,30" marker-end="url(#arrow)" />
  </svg>`;
  document.body.append(host);
  const svg = host.querySelector("svg")!;
  const original = svg.outerHTML;
  const realComputedStyle = window.getComputedStyle.bind(window);
  const spy = vi
    .spyOn(window, "getComputedStyle")
    .mockImplementation((element) => {
      const style = realComputedStyle(element);
      const get = style.getPropertyValue.bind(style);
      const values: Record<string, string> = {
        fill: "rgb(29, 78, 216)",
        stroke: "rgba(0, 0, 0, 0.1)",
        color: "rgb(29, 78, 216)",
        "font-family": '"Noto Sans CJK SC", sans-serif',
        "font-weight": "700",
        rx: "4px",
        "marker-end":
          element.id === "edge"
            ? `url("${new URL("#arrow", document.URL).href}")`
            : "none",
      };
      vi.spyOn(style, "getPropertyValue").mockImplementation(
        (name) => values[name] ?? get(name),
      );
      return style;
    });
  try {
    const source = serializeDiagram(svg);
    const exported = new DOMParser().parseFromString(source, "image/svg+xml");
    expect(source).not.toContain("var(");
    expect(source).not.toContain("--_c");
    expect(exported.querySelector("#task")?.getAttribute("fill")).toBe(
      "rgb(29, 78, 216)",
    );
    expect(exported.querySelector("#task")?.getAttribute("rx")).toBe("4px");
    expect(exported.querySelector("text")?.getAttribute("font-weight")).toBe(
      "700",
    );
    expect(exported.querySelector("#edge")?.getAttribute("marker-end")).toBe(
      "url(#arrow)",
    );
    expect(svg.outerHTML).toBe(original);
  } finally {
    spy.mockRestore();
    host.remove();
  }
});
