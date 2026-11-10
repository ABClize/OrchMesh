import {
  escapeCurrencyDollars,
  normalizeMathDelimiters,
} from "@assistant-ui/react-streamdown";
import { defaultRemarkPlugins, type StreamdownProps } from "streamdown";
import { code } from "@streamdown/code";
import { createMathPlugin } from "@streamdown/math";
import { cjk } from "@streamdown/cjk";
import { markdownComponents } from "./markdown-components";
import remarkGfm from "remark-gfm";
import type {} from "remark-math";
import type { Nodes, Root } from "mdast";
import type { VFile } from "vfile";
import type { Pluggable } from "unified";

// The upstream delimiter normalizer emits $$x$$ for bracket display math.
// remark-math parses a one-line $$ pair as inlineMath; retain LaTeX display
// semantics using parsed nodes, so code and escaped dollars stay untouched.
function remarkDisplayMath() {
  return (tree: Root, file: VFile) => {
    const source = String(file);
    function walk(node: Nodes) {
      if (
        node.type === "root" ||
        node.type === "blockquote" ||
        node.type === "listItem"
      ) {
        node.children.forEach((paragraph, index) => {
          if (paragraph.type !== "paragraph" || paragraph.children.length !== 1)
            return;
          const math = paragraph.children[0];
          if (
            math.type !== "inlineMath" ||
            !source
              .slice(math.position?.start.offset, math.position?.end.offset)
              .startsWith("$$")
          )
            return;
          node.children.splice(index, 1, {
            type: "math",
            value: math.value,
            position: paragraph.position,
            data: {
              hName: "pre",
              hChildren: [
                {
                  type: "element",
                  tagName: "code",
                  properties: { className: ["language-math", "math-display"] },
                  children: [{ type: "text", value: math.value }],
                },
              ],
            },
          });
        });
      }
      if ("children" in node) node.children.forEach(walk);
    }
    walk(tree);
  };
}

// Streamdown owns block parsing and completion. The Mermaid renderer bypasses
// its interactive viewport entirely, keeping normal document scroll/selection.
export const markdownOptions = {
  components: markdownComponents,
  controls: {
    code: { download: false },
    table: false,
  },
  // Read tables in the document flow; only wide tables need their own scroll.
  tableMaxHeight: 0,
  plugins: {
    code,
    math: createMathPlugin({ singleDollarTextMath: true }),
    cjk: {
      ...cjk,
      // The CJK strikethrough extension has its own singleTilde setting.
      remarkPluginsAfter: cjk.remarkPluginsAfter.map((plugin) =>
        typeof plugin === "function"
          ? ([plugin, { singleTilde: false }] satisfies Pluggable)
          : plugin,
      ),
    },
  },
  remarkPlugins: [
    [remarkGfm, { singleTilde: false }],
    defaultRemarkPlugins.codeMeta,
    remarkDisplayMath,
  ],
  translations: {
    close: "关闭",
    copied: "已复制",
    copyCode: "复制代码",
    copyLink: "复制链接",
    copyTable: "复制表格",
    copyTableAsCsv: "复制为 CSV",
    copyTableAsMarkdown: "复制为 Markdown",
    copyTableAsTsv: "复制为 TSV",
    downloadDiagram: "下载图表",
    downloadDiagramAsMmd: "下载 Mermaid 源码",
    downloadDiagramAsPng: "下载 PNG",
    downloadDiagramAsSvg: "下载 SVG",
    downloadFile: "下载文件",
    downloadImage: "下载图片",
    downloadTable: "下载表格",
    downloadTableAsCsv: "下载 CSV",
    downloadTableAsMarkdown: "下载 Markdown",
    errorMermaid: "图表未能渲染，请检查 Mermaid 语法。",
    exitFullscreen: "退出全屏",
    externalLinkWarning: "即将打开外部链接",
    imageNotAvailable: "图片不可用",
    mermaidAriaLabel: "Mermaid 图表",
    openExternalLink: "打开外部链接",
    openLink: "打开链接",
    resetView: "重置视图",
    viewFullscreen: "全屏查看",
    zoomIn: "放大",
    zoomOut: "缩小",
  },
} satisfies Partial<StreamdownProps>;

export function preprocessMarkdown(text: string): string {
  return escapeCurrencyDollars(normalizeMathDelimiters(text));
}
