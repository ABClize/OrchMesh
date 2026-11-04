import { useState } from "react";
import { MarkdownContent } from "@/components/markdown-content";
import { EntityIcon } from "@/components/entity-icon";
import {
  Item,
  ItemHeader,
  ItemTitle,
  ItemContent,
  ItemMedia,
  ItemActions,
} from "@/components/ui/item";
import { Badge } from "@/components/ui/badge";
import {
  TraceCollapsible,
  TraceCollapsibleTrigger,
  TraceCollapsibleContent,
} from "@/components/ui/trace";
import { record } from "./model";
import { contentText, type SessionRecord } from "./sessionTraceModel";
import {
  recordCaption,
  recordElementId,
  recordStatusTone,
} from "./trajectoryPresentation";

export function SessionMessage({
  item,
  selected,
  navigationVersion = 0,
}: {
  item: SessionRecord;
  selected: boolean;
  navigationVersion?: number;
}) {
  const event = item.events.find((event) =>
    ["assistant/message", "user/message"].includes(event.type),
  )!;
  const message = record(event.data.message ?? event.data);
  const text = contentText(message.content);
  const caption = recordCaption(item, false, false);
  const collapsible =
    Array.from(text).length > 320 || text.split("\n").length > 8;
  const [disclosure, setDisclosure] = useState<{
    open: boolean;
    navigation: number;
  } | null>(null);
  const open =
    !collapsible ||
    (selected && disclosure?.navigation !== navigationVersion) ||
    (disclosure?.open ?? false);
  const preview = Array.from(
    text
      .trim()
      .split(/\n\s*\n/, 1)[0]
      .replace(/\s+/g, " "),
  )
    .slice(0, 120)
    .join("");
  const body = (
    <ItemContent className="session-message-body min-w-0">
      {text ? (
        event.type === "assistant/message" ? (
          <MarkdownContent text={text} />
        ) : (
          <pre className="session-message-text">{text}</pre>
        )
      ) : (
        <p className="text-sm text-muted-foreground">没有可显示的文本内容。</p>
      )}
      {!text && message.content !== undefined && (
        <details>
          <summary>查看消息内容</summary>
          <pre className="session-readable-text">
            {JSON.stringify(message.content, null, 2)}
          </pre>
        </details>
      )}
    </ItemContent>
  );
  return (
    <TraceCollapsible
      open={open}
      onOpenChange={(open) =>
        setDisclosure({ open, navigation: navigationVersion })
      }
    >
      <Item variant="muted" size="sm" asChild>
        <article
          id={recordElementId(item.id)}
          className="session-message"
          aria-label={item.name}
          aria-current={selected ? "true" : undefined}
          data-selected={selected}
          data-message-role={
            event.type === "user/message" ? "user" : "assistant"
          }
          tabIndex={-1}
        >
          <ItemHeader>
            <ItemTitle>
              <ItemMedia variant="icon" aria-hidden="true">
                <EntityIcon
                  kind={event.type === "user/message" ? "user" : "agent"}
                />
              </ItemMedia>
              <code>{item.name}</code>
            </ItemTitle>
            <ItemActions>
              {caption && (
                <Badge variant={recordStatusTone(item)}>{caption}</Badge>
              )}
              {collapsible && (
                <TraceCollapsibleTrigger
                  aria-label={`${open ? "收起" : "展开"}${item.name}全文`}
                >
                  {open ? "收起" : "展开全文"}
                </TraceCollapsibleTrigger>
              )}
            </ItemActions>
          </ItemHeader>
          {collapsible && !open && (
            <ItemContent className="min-w-0">
              <div className="session-message-preview">
                {event.type === "assistant/message" ? (
                  <MarkdownContent text={`${preview}…`} />
                ) : (
                  `${preview}…`
                )}
              </div>
            </ItemContent>
          )}
          {collapsible ? (
            <TraceCollapsibleContent variant="plain">
              {body}
            </TraceCollapsibleContent>
          ) : (
            body
          )}
        </article>
      </Item>
    </TraceCollapsible>
  );
}
