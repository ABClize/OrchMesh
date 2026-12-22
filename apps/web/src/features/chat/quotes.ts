export function messageQuote(
  metadata: { custom?: Record<string, unknown> } | undefined,
) {
  const quote = metadata?.custom?.quote;
  if (!quote || typeof quote !== "object" || !("text" in quote))
    return undefined;
  return typeof quote.text === "string" && quote.text ? quote.text : undefined;
}
