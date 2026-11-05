import type { DiagramPlugin } from "streamdown";

// Streamdown owns streaming, errors, zoom and export. This adapter only swaps
// the SVG engine; Pele and individual diagram types load when first needed.
export const peleDiagramPlugin: DiagramPlugin = {
  type: "diagram",
  name: "mermaid",
  language: "mermaid",
  getMermaid: () => ({
    initialize() {},
    async render(id, source) {
      const { renderAsync } = await import("pele/lazy");
      const { svg } = await renderAsync(source, {
        idPrefix: id,
        fontFamily: "sans-serif",
        responsive: true,
        links: false,
        images: false,
      });
      return { svg };
    },
  }),
};
