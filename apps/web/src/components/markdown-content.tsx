import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { markdownBodyComponents } from "@/components/assistant-ui/elements/markdown-text";

// Native history and file previews share the chat renderer's typography. They
// don't have a live message-part runtime and must not resolve remote images.
const components: Components = {
  ...markdownBodyComponents,
  img: () => <span>（图片请从交付文件打开）</span>,
  a: ({ children }) => <span>{children}</span>,
  pre: ({ children }) => (
    <pre className="my-3 overflow-auto rounded-xl border bg-muted/30 p-3.5 text-[13px] leading-relaxed">
      {children}
    </pre>
  ),
  code: ({ children, className }) => (
    <code className={className}>{children}</code>
  ),
};

export function MarkdownContent({ text }: { text: string }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
      {text}
    </ReactMarkdown>
  );
}
