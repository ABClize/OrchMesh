import type { ComponentProps } from "react";
import {
  defaultComponents,
  useIsCodeFenceIncomplete,
  type Components,
  type ExtraProps,
} from "streamdown";
import { MermaidDiagram } from "./mermaid-diagram";

function MarkdownCode({
  className,
  children,
  ...props
}: ComponentProps<"code"> & ExtraProps & { "data-block"?: string }) {
  const isIncomplete = useIsCodeFenceIncomplete();
  if (
    props["data-block"] &&
    className?.split(/\s+/).includes("language-mermaid") &&
    typeof children === "string"
  ) {
    return (
      <MermaidDiagram
        code={children}
        language="mermaid"
        isIncomplete={isIncomplete}
      />
    );
  }
  return (
    <defaultComponents.code className={className} {...props}>
      {children}
    </defaultComponents.code>
  );
}

// Preserve semantic emphasis in transcripts while using Streamdown's styling.
export const markdownComponents = {
  // Use the common component seam: assistant-ui's plugin adapter currently
  // forwards only built-in plugin keys, dropping Streamdown custom renderers.
  code: MarkdownCode,
  strong: ({ children }) => (
    <strong data-streamdown="strong" className="font-semibold">
      {children}
    </strong>
  ),
  em: ({ children }) => (
    <em data-streamdown="em" className="italic">
      {children}
    </em>
  ),
} satisfies Components;
