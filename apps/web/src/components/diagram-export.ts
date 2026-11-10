export type DiagramFormat = "mmd" | "svg" | "png";

// Snapshot presentation at export time. Desktop SVG viewers may understand
// var() fallbacks without supporting the actual custom property definitions.
const presentationProperties = [
  "color",
  "fill",
  "fill-opacity",
  "fill-rule",
  "stroke",
  "stroke-width",
  "stroke-opacity",
  "stroke-dasharray",
  "stroke-dashoffset",
  "stroke-linecap",
  "stroke-linejoin",
  "stroke-miterlimit",
  "opacity",
  "font-family",
  "font-size",
  "font-weight",
  "font-style",
  "font-stretch",
  "letter-spacing",
  "word-spacing",
  "text-anchor",
  "dominant-baseline",
  "stop-color",
  "stop-opacity",
  "flood-color",
  "flood-opacity",
  "lighting-color",
  "marker-start",
  "marker-mid",
  "marker-end",
  "visibility",
  "display",
  "clip-path",
  "mask",
  "filter",
  "paint-order",
  "vector-effect",
];

const colorProperties = new Set([
  "color",
  "fill",
  "stroke",
  "stop-color",
  "flood-color",
  "lighting-color",
]);

function portableColors() {
  const cache = new Map<string, string>();
  let context: CanvasRenderingContext2D | null | undefined;
  return (value: string) => {
    if (!/^(?:color|color-mix|lab|lch|oklab|oklch|light-dark)\(/i.test(value))
      return value;
    const cached = cache.get(value);
    if (cached) return cached;
    if (context === undefined) {
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = 1;
      context = canvas.getContext("2d", { willReadFrequently: true });
    }
    if (!context) throw new Error("浏览器不支持导出颜色转换");
    context.clearRect(0, 0, 1, 1);
    context.fillStyle = value;
    context.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
    const portable = `rgba(${r}, ${g}, ${b}, ${a / 255})`;
    cache.set(value, portable);
    return portable;
  };
}

function localReferences(value: string, ids: Set<string>, documentUrl: string) {
  return value.replace(
    /url\(\s*(['"]?)(.*?)\1\s*\)/g,
    (original, _quote: string, target: string) => {
      const hash = target.lastIndexOf("#");
      if (hash < 0 || (hash > 0 && target.slice(0, hash) !== documentUrl))
        return original;
      const id = target.slice(hash + 1);
      return ids.has(id) ? `url(#${id})` : original;
    },
  );
}

export function serializeDiagram(element: SVGSVGElement) {
  const clone = element.cloneNode(true) as SVGSVGElement;
  const sourceNodes = [
    element,
    ...Array.from(element.querySelectorAll<SVGElement>("*")),
  ];
  const clonedNodes = [
    clone,
    ...Array.from(clone.querySelectorAll<SVGElement>("*")),
  ];
  const ids = new Set(sourceNodes.map((node) => node.id).filter(Boolean));
  const documentUrl = element.ownerDocument.URL.split("#")[0];
  const color = portableColors();
  for (let i = 0; i < sourceNodes.length; i++) {
    const source = sourceNodes[i];
    const target = clonedNodes[i];
    const computed = getComputedStyle(source);
    // First remove custom definitions and resolve variable-based inline styles.
    for (const property of Array.from({ length: target.style.length }, (_, n) =>
      target.style.item(n),
    )) {
      if (property.startsWith("--")) target.style.removeProperty(property);
      else if (target.style.getPropertyValue(property).includes("var(")) {
        const resolved = computed.getPropertyValue(property);
        if (resolved && !resolved.includes("var("))
          target.style.setProperty(property, resolved);
        else target.style.removeProperty(property);
      }
    }
    for (const property of presentationProperties) {
      let value = computed.getPropertyValue(property).trim();
      if (!value || value.includes("var(")) continue;
      if (colorProperties.has(property)) value = color(value);
      value = localReferences(value, ids, documentUrl);
      target.setAttribute(property, value);
      target.style.removeProperty(property);
    }
    // rx/ry as CSS geometry are SVG 2; attributes work in older viewers too.
    for (const property of ["rx", "ry"]) {
      if (
        !source.hasAttribute(property) &&
        !source.style.getPropertyValue(property)
      )
        continue;
      const value = computed.getPropertyValue(property).trim();
      if (value && !value.includes("var("))
        target.setAttribute(property, value);
      target.style.removeProperty(property);
    }
  }
  clone.querySelectorAll("style").forEach((style) => style.remove());
  const backgroundColor = color(
    getComputedStyle(element).getPropertyValue("--pele-bg").trim(),
  );
  if (backgroundColor) {
    const background = document.createElementNS(element.namespaceURI, "rect");
    const box = element
      .getAttribute("viewBox")
      ?.trim()
      .split(/[\s,]+/);
    background.setAttribute("x", box?.[0] ?? "0");
    background.setAttribute("y", box?.[1] ?? "0");
    background.setAttribute("width", box?.[2] ?? "100%");
    background.setAttribute("height", box?.[3] ?? "100%");
    background.setAttribute("fill", backgroundColor);
    clone.insertBefore(background, clone.firstChild);
  }
  return new XMLSerializer().serializeToString(clone);
}

function download(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

async function toPng(svg: string, element: SVGSVGElement) {
  const viewBox = element
    .getAttribute("viewBox")
    ?.trim()
    .split(/[\s,]+/)
    .map(Number);
  const width = viewBox?.[2] || element.getBoundingClientRect().width;
  const height = viewBox?.[3] || element.getBoundingClientRect().height;
  if (!(width > 0 && height > 0)) throw new Error("图表尺寸不可用");

  // Allocate raster buffers only on demand, and cap large diagrams at 4096px.
  const scale = Math.min(2, 4096 / width, 4096 / height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.ceil(width * scale));
  canvas.height = Math.max(1, Math.ceil(height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("浏览器不支持 PNG 导出");
  const image = new Image();
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  try {
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("无法读取图表图片"));
      image.src = url;
    });
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise<Blob>((resolve, reject) =>
      canvas.toBlob(
        (blob) => (blob ? resolve(blob) : reject(new Error("PNG 导出失败"))),
        "image/png",
      ),
    );
  } finally {
    URL.revokeObjectURL(url);
  }
}

export async function downloadDiagram(
  source: string,
  element: SVGSVGElement | null,
  format: DiagramFormat,
) {
  if (format === "mmd") {
    download(
      new Blob([source], { type: "text/plain;charset=utf-8" }),
      "diagram.mmd",
    );
    return;
  }
  if (!element) throw new Error("请等待图表渲染完成");
  const svg = serializeDiagram(element);
  const blob =
    format === "png"
      ? await toPng(svg, element)
      : new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
  download(blob, `diagram.${format}`);
}
