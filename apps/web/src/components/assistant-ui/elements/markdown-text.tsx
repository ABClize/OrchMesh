"use client";

import { memo, type FC } from "react";
import type { TextMessagePartProps } from "@assistant-ui/react";
import { StreamdownTextPrimitive } from "@assistant-ui/react-streamdown";
import {
  markdownOptions,
  preprocessMarkdown,
} from "@/components/markdown-options";

// Keep assistant-ui's message-part ownership; Streamdown owns block parsing,
// incomplete syntax, highlighting and controls for every streamed update.
export const MarkdownText: FC<Partial<TextMessagePartProps>> = memo(
  function MarkdownText() {
    return (
      <StreamdownTextPrimitive
        {...markdownOptions}
        preprocess={preprocessMarkdown}
        className="aui-md min-w-0"
        defer
        smooth={false}
      />
    );
  },
);
