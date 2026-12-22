// @vitest-environment jsdom
import { afterEach, expect, test, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { AgentCard } from "./AgentCard";
import type { Agent } from "./catalog";

afterEach(cleanup);

const agent: Agent = {
  id: "12345678-abcd",
  name: "销售助手",
  description: "分析销售报表",
  published_version: "published-v1",
  has_unpublished_changes: true,
  draft_error: null,
  revision: 4,
  candidate_version: "candidate-1",
  draft: {
    name: "销售助手",
    description: "分析销售报表",
    instructions: "按最新口径分析销售",
    tools: [],
  },
};

function page(value = agent, mine = true) {
  const actions = {
    onTrial: vi.fn(),
    onUnpublish: vi.fn(),
    onStart: vi.fn(),
    onEdit: vi.fn(),
    onPublish: vi.fn(),
    onComments: vi.fn(),
    onDelete: vi.fn(),
  };
  const card = mine
    ? value
    : {
        id: value.id,
        name: value.name,
        description: value.description,
        published_version: "published-v1",
        shareable: false,
        tools: ["web"],
      };
  render(<AgentCard agent={card} busy={false} {...actions} />);
  return actions;
}

test("unpublished changes keep editing, draft trials and published use distinct", () => {
  const { onEdit, onStart, onTrial } = page();
  expect(screen.getByText("有未发布修改")).toBeTruthy();
  expect(screen.getByText("编号 12345678")).toBeTruthy();
  expect(
    screen.getByText("这里显示当前草稿，已发布版本保持不变。"),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  expect(onEdit).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "试运行草稿" }));
  fireEvent.click(screen.getByRole("button", { name: "开始对话" }));
  expect(onTrial).toHaveBeenCalledWith(agent);
  expect(onStart).toHaveBeenCalledOnce();
});

test("invalid draft remains editable and does not block the published version", () => {
  const { onEdit, onStart } = page({
    ...agent,
    draft_error: "资料已删除，请编辑草稿后重试。",
  });
  expect(screen.getByText("草稿有问题，请编辑后再试运行。")).toBeTruthy();
  const trial = screen.getByRole<HTMLButtonElement>("button", {
    name: "试运行草稿",
  });
  expect(trial.disabled).toBe(true);
  fireEvent.click(trial);
  expect(onStart).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "编辑" }));
  expect(onEdit).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "开始对话" }));
  expect(onStart).toHaveBeenCalledOnce();
});

test("public cards expose only the published version and preserve the identifier", () => {
  const { onStart } = page(agent, false);
  expect(screen.getByText("已发布")).toBeTruthy();
  expect(screen.queryByText("有未发布修改")).toBeNull();
  expect(screen.queryByRole("button", { name: "编辑" })).toBeNull();
  expect(screen.queryByRole("button", { name: "试运行草稿" })).toBeNull();
  expect(screen.getByText("编号 12345678")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "开始对话" }));
  expect(onStart).toHaveBeenCalledOnce();
});

test("unpublished agents have no misleading published-version action", () => {
  const { onTrial } = page({ ...agent, published_version: null });
  expect(screen.getByText("草稿")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "开始对话" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "试运行草稿" }));
  expect(onTrial).toHaveBeenCalledOnce();
});
