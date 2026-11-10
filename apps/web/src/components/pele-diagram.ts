// Both the engine and individual diagram types load only when first needed.
// Model content enters Pele's parser, never a raw HTML/SVG insertion path.
export async function renderPeleDiagram(id: string, source: string) {
  const { renderAsync } = await import("pele/lazy");
  const { svg } = await renderAsync(source, {
    idPrefix: id,
    fontFamily: "sans-serif",
    responsive: true,
    links: false,
    images: false,
  });
  return svg;
}
