// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { SessionMessage } from "./SessionMessage";
import { sessionRecords, type NativeEvent } from "./sessionTraceModel";

afterEach(cleanup);

function message(text: string, role = "assistant") {
  const event: NativeEvent = {
    seq: 1,
    type: `${role}/message`,
    data: { content: [{ type: "text", text }] },
    time: 0,
    task_id: "task",
    ownership: "task",
  };
  return sessionRecords("native:conversation:session", [event])[0];
}
const longText = `${"这是一段完整的原始说明。".repeat(40)}\n\n**结尾标记**\n\n|列|值|\n|---|---|\n|原始字段|保留内容|`;

test("short replies remain readable inline without a redundant disclosure", () => {
  render(<SessionMessage item={message("**已处理**")} selected={false} />);
  expect(screen.getByText("已处理").tagName).toBe("STRONG");
  expect(screen.queryByRole("button", { name: /全文/ })).toBeNull();
});

test("long replies default to a preview and reveal complete markdown on demand", async () => {
  const item = message(longText);
  const original = structuredClone(item);
  render(<SessionMessage item={item} selected={false} />);
  const expand = screen.getByRole("button", {
    name: "展开assistant/message全文",
  });
  expect(expand).toHaveAttribute("aria-expanded", "false");
  expect(screen.getByText(/这是一段完整的原始说明。.*…/)).toBeVisible();
  expect(screen.queryByText("结尾标记")).toBeNull();
  expect(screen.queryByRole("table")).toBeNull();
  fireEvent.click(expand);
  expect(screen.getByText("结尾标记").tagName).toBe("STRONG");
  expect(screen.getByRole("table")).toHaveTextContent("原始字段保留内容");
  fireEvent.click(
    screen.getByRole("button", { name: "收起assistant/message全文" }),
  );
  await waitFor(() => expect(screen.queryByRole("table")).toBeNull());
  expect(item).toEqual(original);
});

test("multiline user messages use the same disclosure and keep whitespace intact", () => {
  const text = Array.from({ length: 10 }, (_, index) => `  行 ${index}`).join(
    "\n",
  );
  const view = render(
    <SessionMessage item={message(text, "user")} selected={false} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "展开user/message全文" }));
  expect(view.container.querySelector("pre")?.textContent).toBe(text);
});

test("explicit message navigation reveals the full content while background updates preserve a manual collapse", () => {
  const item = message(longText);
  const view = render(
    <SessionMessage item={item} selected navigationVersion={1} />,
  );
  expect(
    screen.getByRole("button", { name: "收起assistant/message全文" }),
  ).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(
    screen.getByRole("button", { name: "收起assistant/message全文" }),
  );
  view.rerender(
    <SessionMessage
      item={message(`${longText}\n补充内容`)}
      selected
      navigationVersion={1}
    />,
  );
  expect(
    screen.getByRole("button", { name: "展开assistant/message全文" }),
  ).toHaveAttribute("aria-expanded", "false");
  view.rerender(<SessionMessage item={item} selected navigationVersion={2} />);
  expect(
    screen.getByRole("button", { name: "收起assistant/message全文" }),
  ).toHaveAttribute("aria-expanded", "true");
});
