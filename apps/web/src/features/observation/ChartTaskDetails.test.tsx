// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { StrictMode, useState } from "react";
import { afterEach, expect, test } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ChartTaskDetails } from "./ChartTaskDetails";
import type { Call } from "./model";

afterEach(cleanup);
const call: Call = {
  id: "historical",
  root_id: "historical",
  kind: "chat",
  parent_id: null,
  conversation_id: "conversation",
  session_id: "session",
  session_legacy: false,
  agent_id: null,
  version_id: null,
  name: "OrchMesh",
  prompt: "历史请求",
  status: "succeeded",
  activity: "succeeded",
  worker_attached: false,
  created_at: "2026-11-03T01:00:00Z",
  finished_at: "2026-11-03T01:00:01Z",
  error: null,
  sandbox_requested: false,
  revision: 1,
};
test("StrictMode effect replay keeps the original opener and close restores keyboard focus", () => {
  function Harness() {
    const [open, setOpen] = useState(false);
    return (
      <>
        <button onClick={() => setOpen(true)}>历史工具记录</button>
        {open && (
          <ChartTaskDetails
            call={call}
            label="请求 1"
            onClose={() => setOpen(false)}
          />
        )}
      </>
    );
  }
  render(
    <StrictMode>
      <Harness />
    </StrictMode>,
  );
  const opener = screen.getByRole("button", { name: "历史工具记录" });
  opener.focus();
  fireEvent.click(opener);
  expect(screen.getByRole("region", { name: "历史任务详情" })).toHaveFocus();
  fireEvent.click(screen.getByRole("button", { name: "关闭历史任务详情" }));
  expect(opener).toHaveFocus();
});
