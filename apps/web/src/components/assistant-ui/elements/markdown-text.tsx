"use client";

import { memo, type ComponentProps, type ComponentType, type FC } from "react";
import type { TextMessagePartProps } from "@assistant-ui/react";
import { StreamdownTextPrimitive } from "@assistant-ui/react-streamdown";
import type { StreamdownProps } from "streamdown";
import {
  markdownOptions,
  preprocessMarkdown,
} from "@/components/markdown-options";

// The adapter forwards controls unchanged, but its declaration still limits
// code controls to booleans. Use the installed core's granular control type.
const NativeStreamdownTextPrimitive = StreamdownTextPrimitive as ComponentType<
  Omit<ComponentProps<typeof StreamdownTextPrimitive>, "controls"> &
    Pick<StreamdownProps, "controls">
>;

// Keep assistant-ui's message-part ownership; Streamdown owns block parsing,
// incomplete syntax, highlighting and controls for every streamed update.
export const MarkdownText: FC<Partial<TextMessagePartProps>> = memo(
  function MarkdownText() {
    return (
      <NativeStreamdownTextPrimitive
        {...markdownOptions}
        preprocess={preprocessMarkdown}
        className="aui-md min-w-0"
        defer
        smooth={false}
      />
    );
  },
);
