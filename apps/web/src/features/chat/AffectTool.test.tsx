// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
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
vi.mock("./ToolDetailsAction", () => ({
  ToolDetailsAction: ({ toolCallId }: { toolCallId: string }) => (
    <span>详情 {toolCallId}</span>
  ),
}));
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
