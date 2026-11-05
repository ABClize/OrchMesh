// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

import {
  AssistantRuntimeProvider,
  MessagePrimitive,
  ThreadPrimitive,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";

import { MarkdownContent } from "./markdown-content";
import { MarkdownText } from "./assistant-ui/elements/markdown-text";

function AssistantText() {
  return <MessagePrimitive.Parts components={{ Text: MarkdownText }} />;
}
const messageComponents = {
  AssistantMessage: AssistantText,
  UserMessage: () => null,
};
function LiveMarkdown({
  text,
  running = false,
}: {
  text: string;
  running?: boolean;
}) {
  const messages: ThreadMessage[] = [
    {
      id: "markdown-test",
      role: "assistant",
      createdAt: new Date(0),
      metadata: {
        custom: {},
        unstable_state: null,
        unstable_annotations: [],
        unstable_data: [],
        steps: [],
      },
      content: [{ type: "text", text }],
      status: running
        ? { type: "running" }
        : { type: "complete", reason: "stop" },
    },
  ];
  const runtime = useExternalStoreRuntime({
    messages,
    isRunning: running,
    convertMessage: (message) => message,
    onNew: async () => {},
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Messages components={messageComponents} />
    </AssistantRuntimeProvider>
  );
}

Element.prototype.scrollTo ??= function () {};

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      callback: IntersectionObserverCallback;
      constructor(callback: IntersectionObserverCallback) {
        this.callback = callback;
      }
      observe(target: Element) {
        this.callback(
          [{ isIntersecting: true, target } as IntersectionObserverEntry],
          this as unknown as IntersectionObserver,
        );
      }
      takeRecords() {
        return [];
      }
      unobserve() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe.each(["history", "chat"] as const)("%s Markdown", (surface) => {
  function content(text: string) {
    return surface === "chat" ? (
      <LiveMarkdown text={text} />
    ) : (
      <MarkdownContent text={text} />
    );
  }

  test("temperature ranges retain single tildes while explicit double-tilde deletion still works", () => {
    const { container } = render(
      content(
        "未来参考：11-06 多云转晴 11~21℃；11-07 小雨 13~19℃；11-08 小雨 8~16℃。\n\n~~明确删除~~",
      ),
    );
    expect(container.querySelectorAll("del")).toHaveLength(1);
    expect(container.querySelector("del")?.textContent).toBe("明确删除");
    expect(container.textContent).toContain(
      "11~21℃；11-07 小雨 13~19℃；11-08 小雨 8~16℃",
    );
  });

  test("inline and display LaTeX render without interpreting currency or code as math", () => {
    const { container } = render(
      content(
        String.raw`行内 $a^2+b^2=c^2$ 与 \(E=mc^2\)；双美元行内 $$x+1$$。

\[
\int_0^1 x^2\,dx=\frac{1}{3}
\]

价格 $5 和 $19.99；代码：\`\(x\)\`。`.replaceAll("\\`", "`"),
      ),
    );
    expect(container.querySelectorAll(".katex")).toHaveLength(4);
    expect(container.querySelectorAll(".katex-display")).toHaveLength(1);
    expect(container.querySelector("code")?.textContent).toBe(
      String.raw`\(x\)`,
    );
    expect(container.textContent).toContain("价格 $5 和 $19.99");
  });

  test("renders Chinese emphasis, a table, code highlighting and a Pele diagram", async () => {
    const { container } = render(
      content(
        [
          "中文**加粗**以及~~删除~~。",
          "| 名称 | 数值 |\n| --- | --- |\n| 温度 | 11~21℃ |",
          "```typescript\nconst greeting: string = '你好';\n```",
          "```mermaid\nflowchart TD\n A[用户] --> B[OrchMesh]\n```",
        ].join("\n\n"),
      ),
    );
    expect(
      container.querySelector('[data-streamdown="strong"]')?.textContent,
    ).toBe("加粗");
    expect(container.querySelector("td")?.textContent).toBe("温度");
    await waitFor(() =>
      expect(container.querySelector("svg.pele-flowchart")).not.toBeNull(),
    );
    await waitFor(() =>
      expect(container.querySelector('span[style*="--sdm-c"]')).not.toBeNull(),
    );
    expect(container.textContent).toContain("你好");
  });
});

test("streamed blocks stay mounted while an unfinished tail grows and complete content is preserved", async () => {
  const start = "# 已完成的标题\n\n正在**生成";
  const end = start + "中的段落**。\n\n11~21℃；13~19℃。";
  const view = render(<LiveMarkdown text={start} running />);
  const heading = view.container.querySelector("h1");
  expect(
    view.container.querySelector('[data-streamdown="strong"]')?.textContent,
  ).toBe("生成");
  view.rerender(<LiveMarkdown text={end} running />);
  await waitFor(() =>
    expect(view.container.textContent).toContain("11~21℃；13~19℃。"),
  );
  expect(view.container.querySelector("h1")).toBe(heading);
  view.rerender(<LiveMarkdown text={end} />);
  await waitFor(() =>
    expect(
      view.container.querySelector('[data-status="complete"]'),
    ).not.toBeNull(),
  );
  expect(view.container.textContent).toContain("11~21℃；13~19℃。");
  expect(view.container.querySelectorAll("del")).toHaveLength(0);
});

test("historical links and images remain inert and unsafe HTML is sanitized", () => {
  const { container } = render(
    <MarkdownContent
      text={
        '[链接](https://example.com) ![远程图片](https://example.com/private.png)\n\n<script>alert(1)</script><img src="x" onerror="alert(1)">'
      }
    />,
  );
  expect(container.querySelectorAll("a,img,script")).toHaveLength(0);
  expect(container.textContent).toContain("链接");
});
