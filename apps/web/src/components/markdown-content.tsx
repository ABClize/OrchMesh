import { useMemo } from "react";
import { Streamdown, type Components } from "streamdown";
import { markdownOptions, preprocessMarkdown } from "./markdown-options";
import { markdownComponents } from "./markdown-components";

// Historical records and file previews share the live renderer. Their links
// remain plain text and images never resolve remote resources.
export function MarkdownContent({
  text,
  imagePlaceholder = "（图片请从交付文件打开）",
}: {
  text: string;
  imagePlaceholder?: string;
}) {
  const components = useMemo<Components>(
    () => ({
      ...markdownComponents,
      img: () => <span>{imagePlaceholder}</span>,
      a: ({ children }) => <span>{children}</span>,
    }),
    [imagePlaceholder],
  );
  return (
    <Streamdown
      {...markdownOptions}
      mode="static"
      components={components}
      className="aui-md min-w-0"
    >
      {preprocessMarkdown(text)}
    </Streamdown>
  );
}
