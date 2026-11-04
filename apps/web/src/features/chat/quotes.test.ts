import { expect, test } from "vitest";
import { messageQuote, splitQuotedPrompt } from "./quotes";

test("persisted multiline quotes keep the question and quoted whitespace separate", () => {
  expect(
    splitQuotedPrompt(
      "解释这段话\n\n引用内容：\n> 第一行\n> \n> > 原文引用\n> 最后一行",
    ),
  ).toEqual({
    text: "解释这段话",
    quote: "第一行\n\n> 原文引用\n最后一行",
  });
  expect(splitQuotedPrompt("普通消息")).toEqual({ text: "普通消息" });
  const ordinary = "这只是标记\n\n引用内容：\n并没有引用块";
  expect(splitQuotedPrompt(ordinary)).toEqual({ text: ordinary });
});

test("native composer quote metadata is read without turning its content into commands", () => {
  expect(
    messageQuote({
      custom: { quote: { text: "/agent-creator", messageId: "reply" } },
    }),
  ).toBe("/agent-creator");
  expect(messageQuote({ custom: { quote: { text: 5 } } })).toBeUndefined();
  expect(messageQuote(undefined)).toBeUndefined();
});
