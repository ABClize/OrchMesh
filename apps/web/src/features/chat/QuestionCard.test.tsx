// @vitest-environment jsdom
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
            options: [{ label: "Chinese" }, { label: "English" }],
          },
        ],
      }}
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
    answers: [{ id: "q", selected: ["Chinese"], custom: undefined }],
  });
});
