import { record } from "@/features/observation/model";

/** Pi projects plain tool results to a string. Details may keep the text parts. */
export function toolResult(value: unknown): Record<string, unknown> {
  const text =
    typeof value === "string"
      ? value
      : Array.isArray(value)
        ? value
            .filter((part) => part?.type === "text")
            .map((part) => part.text)
            .join("")
        : "";
  try {
    return record(JSON.parse(text));
  } catch {
    return {};
  }
}
