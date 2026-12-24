// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QuestionCard } from "./QuestionCard";

afterEach(cleanup);

test("question requires explicit input and preserves official question ids", () => {
  const act = vi.fn().mockResolvedValue(true);
  render(
    <QuestionCard
      request={{
        id: "r",
        questions: [
          {
            id: "q",
            question: "Choose language",
            multi_select: false,
            options: [{ label: "Chinese" }, { label: "English" }],
          },
        ],
      }}
      actor="主助手"
      disabled={false}
      act={act}
    />,
  );
  expect(
    (screen.getByRole("button", { name: "提交回答" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("radio", { name: "Chinese" }));
  fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
  expect(act).toHaveBeenCalledWith({
    kind: "question",
    share_answer: false,
    answers: [{ id: "q", selected: ["Chinese"], custom: undefined }],
  });
});

test("custom text and multi-select answers are mutually exclusive", () => {
  const act = vi.fn();
  render(
    <QuestionCard
      request={{
        id: "test",
        questions: [
          {
            id: "tags",
            question: "标签",
            multi_select: true,
            options: [{ label: "甲" }, { label: "乙" }],
          },
        ],
      }}
      actor="研究者"
      disabled={false}
      act={act}
    />,
  );
  const [first, second] = screen.getAllByRole("checkbox");
  const custom = screen.getByRole("textbox");
  fireEvent.click(first);
  fireEvent.click(second);
  fireEvent.change(custom, { target: { value: "丙" } });
  expect(first).not.toBeChecked();
  expect(second).not.toBeChecked();
  fireEvent.click(screen.getByRole("button"));
  expect(act).toHaveBeenLastCalledWith({
    kind: "question",
    share_answer: false,
    answers: [{ id: "tags", selected: [], custom: "丙" }],
  });
  fireEvent.click(first);
  fireEvent.click(second);
  expect(custom).toHaveValue("");
  fireEvent.click(screen.getByRole("button"));
  expect(act).toHaveBeenLastCalledWith({
    kind: "question",
    share_answer: false,
    answers: [{ id: "tags", selected: ["甲", "乙"] }],
  });
});

test("multiple questions link to the first missing answer without submitting", () => {
  const act = vi.fn();
  render(
    <QuestionCard
      request={{
        id: "form",
        questions: ["统计范围", "检验标准", "月份"].map((question) => ({
          id: question,
          question,
          multi_select: false,
          options: [{ label: "相同" }, { label: "不同" }],
        })),
      }}
      actor="质检助手"
      disabled={false}
      act={act}
    />,
  );
  const submit = screen.getByRole("button", { name: "提交回答" });
  const choices = screen.getAllByRole("radio", { name: "相同" });
  fireEvent.click(choices[2]);
  expect(screen.getByText("已答 1 / 3")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "前往第 1 题" }));
  expect(screen.getByText("统计范围")).toHaveFocus();
  fireEvent.click(choices[0]);
  fireEvent.change(screen.getAllByRole("textbox")[1], {
    target: { value: "  " },
  });
  expect(submit).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "前往第 2 题" }));
  expect(screen.getByText("检验标准")).toHaveFocus();
  fireEvent.click(choices[1]);
  expect(screen.queryByRole("button", { name: /前往/ })).toBeNull();
  expect(screen.getByText("已答 3 / 3")).toBeVisible();
  expect(submit).toBeEnabled();
  expect(act).not.toHaveBeenCalled();
});
