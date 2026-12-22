// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ToolCallMessagePartProps } from "@assistant-ui/react";
import { AffectTool } from "./AffectTool";
import { ToolFallback } from "@/components/assistant-ui/elements/tool-fallback.aui";
import { toolLabel } from "@/lib/toolLabels";

const card = vi.hoisted(() => vi.fn());
vi.mock("@/components/ui/tool-call-card-clean", () => ({
  ToolCallCard: (props: { name: string; args: string; result: unknown }) => {
    card(props);
    return <div>{props.name}</div>;
  },
}));
vi.mock("@/components/assistant-ui/elements/tool-fallback.aui", () => ({
  ToolFallback: vi.fn((props: ToolCallMessagePartProps) => (
    <div>{props.toolName}</div>
  )),
}));
vi.mock("../workspace/Delivery", () => ({ Delivery: () => <div>文件</div> }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function props(
  status: ToolCallMessagePartProps["status"],
): ToolCallMessagePartProps {
  return {
    type: "tool-call",
    toolCallId: "bash-call",
    toolName: "bash",
    args: { command: "echo safe" },
    argsText: '{"command":"echo safe"}',
    result: "safe",
    status,
    addResult: vi.fn(),
    resume: vi.fn(),
    respondToApproval: vi.fn().mockResolvedValue(undefined),
  };
}

test("a plain display title keeps the actual arguments and result unchanged", () => {
  const original = props({ type: "complete" });
  render(<AffectTool {...original} />);
  expect(screen.getByText("运行命令")).toBeTruthy();
  expect(card.mock.calls[0][0]).toMatchObject({
    name: "运行命令",
    args: original.argsText,
    result: original.result,
  });
  expect(original.toolName).toBe("bash");
});

test.each<ToolCallMessagePartProps["status"]>([
  { type: "requires-action", reason: "tool-calls" },
  { type: "incomplete", reason: "cancelled" },
])(
  "approval and interruption renderers retain the original tool identity ($type)",
  (status) => {
    const original = props(status);
    render(<AffectTool {...original} />);
    expect(card).not.toHaveBeenCalled();
    const forwarded = vi.mocked(ToolFallback).mock.calls[0][0];
    expect(forwarded).toMatchObject(original);
    expect(forwarded.toolName).toBe("bash");
    expect(forwarded.respondToApproval).toBe(original.respondToApproval);
  },
);

test("unregistered plugin names stay distinguishable and are never guessed from substrings", () => {
  expect(toolLabel("plugin_read_invoice")).toBe("plugin_read_invoice");
  expect(toolLabel("plugin_read_contract")).toBe("plugin_read_contract");
  expect(toolLabel("constructor")).toBe("constructor");
});

test.each(["save_agent_draft", "list_agent_drafts"])(
  "%s card opens its own configuration without running or publishing",
  (toolName) => {
    const listener = vi.fn();
    window.addEventListener("orchmesh:agent-draft", listener);
    const saved = {
      kind: "orchmesh.agent-draft",
      status: "draft",
      draft_id: "own-agent",
      card_id: "save-one",
      changed_fields: [],
      revision: 5,
      definition: {
        name: "周报助手",
        description: "整理周报",
        instructions: "整理",
      },
    };
    render(
      <AffectTool
        {...props({ type: "complete" })}
        toolName={toolName}
        result={JSON.stringify(saved)}
      />,
    );
    expect(
      screen.getByText(/发布后所有平台用户可用 · 任务复用已关闭/),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "查看配置" }));
    expect(listener.mock.calls[0][0].detail).toBe("own-agent");
    expect(screen.queryByRole("button", { name: "发布" })).toBeNull();
    expect(card).not.toHaveBeenCalled();
    window.removeEventListener("orchmesh:agent-draft", listener);
  },
);

test("failed save never renders a saved agent card", () => {
  render(
    <AffectTool
      {...props({ type: "complete" })}
      toolName="save_agent_draft"
      isError
      result={JSON.stringify({
        kind: "orchmesh.agent-draft",
        status: "draft",
        draft_id: "fake",
        definition: { name: "Fake", description: "" },
      })}
    />,
  );
  expect(screen.queryByRole("button", { name: "查看配置" })).toBeNull();
  expect(card).toHaveBeenCalled();
});
