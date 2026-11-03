import { MarkdownContent } from "@/components/markdown-content";
import { record } from "./model";
import { contentText, type SessionRecord } from "./sessionTraceModel";
import { recordCaption, recordElementId } from "./trajectoryPresentation";

export function SessionMessage({
  item,
  selected,
}: {
  item: SessionRecord;
  selected: boolean;
}) {
  const event = item.events.find((event) =>
    ["assistant/message", "user/message"].includes(event.type),
  )!;
  const message = record(event.data.message ?? event.data);
  const text = contentText(message.content);
  const caption = recordCaption(item, false, false);
  return (
    <article
      id={recordElementId(item.id)}
      className="session-message"
      aria-label={item.name}
      aria-current={selected ? "true" : undefined}
      data-selected={selected}
      tabIndex={-1}
    >
      <header>
        <span>{item.name}</span>
        {caption && (
          <span className={item.state === "error" ? "text-destructive" : ""}>
            {caption}
          </span>
        )}
      </header>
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
    </article>
  );
}
