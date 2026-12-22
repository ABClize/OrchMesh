import { Button } from "@/components/ui/button";
import { MarkdownContent } from "@/components/markdown-content";
import { record } from "./model";
import type { ExecutionSpan } from "./traceModel";
import { ModelTiming } from "./ModelTiming";
import {
  contentText,
  recordSummary,
  recordTaskIds,
  toolArguments,
  type SessionRecord,
} from "./sessionTraceModel";

function Value({ value }: { value: unknown }) {
  if (value === null || value === undefined)
    return <span>{String(value)}</span>;
  if (Array.isArray(value))
    return (
      <ul className="session-detail-values">
        {value.map((item, index) => (
          <li key={index}>
            <Value value={item} />
          </li>
        ))}
      </ul>
    );
  if (typeof value === "object")
    return (
      <dl className="session-detail-fields">
        {Object.entries(record(value)).map(([key, item]) => (
          <div key={key}>
            <dt>{key}</dt>
            <dd>
              <Value value={item} />
            </dd>
          </div>
        ))}
      </dl>
    );
  return <pre className="session-readable-text">{String(value)}</pre>;
}

export function SessionRecordDetail({
  item,
  hasMore,
  onSelectTask,
  availableTaskIds,
  labels = "protocol",
}: {
  item: SessionRecord | ExecutionSpan;
  hasMore: boolean;
  onSelectTask?: (id: string) => void;
  availableTaskIds?: ReadonlySet<string>;
  labels?: "protocol" | "friendly";
}) {
  const call = item.events.find((event) => event.type === "tool/call");
  const result = item.events.find((event) => event.type === "tool/result");
  const messageEvent = item.events.find((event) =>
    ["assistant/message", "user/message"].includes(event.type),
  );
  const message = messageEvent
    ? record(messageEvent.data.message ?? messageEvent.data)
    : null;
  const output = result ? record(result.data.message) : null;
  const args = call ? toolArguments(call.data.arguments) : {};
  const summary = recordSummary(item);
  const relatedTasks = recordTaskIds(item);
  const assistantContent = (
    <div className="session-markdown">
      <MarkdownContent
        text={contentText(message?.content) || "没有可显示的文本内容。"}
      />
    </div>
  );
  return (
    <section className="session-record-detail" aria-label="所选记录详情">
      {item.kind === "model" && <ModelTiming item={item} />}
      {call && Object.keys(args).length > 0 && (
        <section>
          <h4>{labels === "friendly" ? "调用参数" : "arguments"}</h4>
          <Value value={args} />
        </section>
      )}
      {output && (
        <section>
          <h4>
            {labels === "friendly"
              ? output.isUnknown
                ? "返回结果 · 结果未知"
                : output.isError
                  ? "返回结果 · 调用失败"
                  : "返回结果"
              : output.isUnknown
                ? "tool/result · isUnknown: true"
                : output.isError
                  ? "tool/result · isError: true"
                  : "tool/result"}
          </h4>
          {contentText(output.content) ? (
            <pre className="session-readable-text">
              {contentText(output.content)}
            </pre>
          ) : (
            <Value value={output.content} />
          )}
        </section>
      )}
      {call && !result && (
        <p className="text-sm text-muted-foreground">
          {hasMore ? "加载后续记录可查看执行结果。" : "没有找到执行结果。"}
        </p>
      )}
      {message && (
        <section>
          {messageEvent?.type === "assistant/message" ? (
            item.kind === "model" ? (
              <details>
                <summary className="cursor-pointer text-xs text-muted-foreground">
                  assistant/message
                </summary>
                {assistantContent}
              </details>
            ) : (
              assistantContent
            )
          ) : (
            <pre className="session-readable-text">
              {contentText(message.content) || "没有可显示的文本内容。"}
            </pre>
          )}
        </section>
      )}
      {!call && !message && summary && (
        <p className="text-sm text-muted-foreground">{summary}</p>
      )}
      {onSelectTask &&
        relatedTasks.map((id, index) =>
          availableTaskIds?.has(id) ? (
            <Button
              key={id}
              variant="outline"
              size="sm"
              onClick={() => onSelectTask(id)}
            >
              查看关联任务{relatedTasks.length > 1 ? ` ${index + 1}` : ""}
            </Button>
          ) : (
            <p key={id} className="text-xs text-muted-foreground">
              关联任务不在当前对话中。
            </p>
          ),
        )}
    </section>
  );
}
