import { expect, test } from "vitest";
import { messageQuote } from "./quotes";

test("native composer quote metadata is read without turning its content into commands", () => {
  expect(
    messageQuote({
      custom: { quote: { text: "/agent-creator", messageId: "reply" } },
    }),
  ).toBe("/agent-creator");
  expect(messageQuote({ custom: { quote: { text: 5 } } })).toBeUndefined();
  expect(messageQuote(undefined)).toBeUndefined();
});
