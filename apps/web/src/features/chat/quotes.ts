const marker = "\n\n引用内容：\n";

/** Keep the persisted question and its quoted context readable after reload. */
export function splitQuotedPrompt(text: string) {
  const index = text.lastIndexOf(marker);
  if (index < 0) return { text };
  const lines = text.slice(index + marker.length).split("\n");
  if (!lines.every((line) => line.startsWith("> "))) return { text };
  return {
    text: text.slice(0, index),
    quote: lines.map((line) => line.slice(2)).join("\n"),
  };
}

export function messageQuote(
  metadata: { custom?: Record<string, unknown> } | undefined,
) {
  const quote = metadata?.custom?.quote;
  if (!quote || typeof quote !== "object" || !("text" in quote))
    return undefined;
  return typeof quote.text === "string" && quote.text ? quote.text : undefined;
}
