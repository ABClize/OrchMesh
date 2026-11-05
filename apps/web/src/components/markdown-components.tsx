import type { Components } from "streamdown";

// Preserve semantic emphasis in transcripts while using Streamdown's styling.
export const markdownComponents = {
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
