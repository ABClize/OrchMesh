// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ComposerPrimitive } from "@assistant-ui/react";
import { afterEach, expect, test, vi } from "vitest";

const { send, createSender } = vi.hoisted(() => {
  const send = vi.fn();
  return { send, createSender: vi.fn(() => send) };
});
vi.mock("./commands", () => ({ createDraftSender: createSender }));
vi.mock("./ReasoningSettings", () => ({ ReasoningSettings: () => null }));
vi.mock("@/components/assistant-ui/elements/thread.aui", () => ({
  Thread: ({
    components: { Welcome },
  }: {
    components: { Welcome: React.ComponentType };
  }) => (
    <ComposerPrimitive.Root>
      <Welcome />
      <ComposerPrimitive.Input aria-label="草稿" />
      <ComposerPrimitive.Send>发送</ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  ),
}));
import { DraftChat } from "./DraftChat";
import { skillDirective } from "./skillTokens";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

test.each(["agent-creator", "skill-creator"] as const)(
  "%s preselects the skill without sending and preserves the ordinary draft",
  async (name) => {
    const query = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: Infinity } },
    });
    const skill = {
      id: "creator-id",
      revision: "creator-version",
      name,
      kind: "published" as const,
      description: "Create",
      category: "",
    };
    query.setQueryData(["capabilities", "new"], { skills: [skill] });
    const busy = vi.fn();
    const started = vi.fn();
    function view(agentCreation: boolean) {
      return (
        <QueryClientProvider client={query}>
          <DraftChat
            key={String(agentCreation)}
            ownerId="alice"
            creatorSkill={agentCreation ? name : null}
            onBusyChange={busy}
            onStarted={started}
          />
        </QueryClientProvider>
      );
    }
    const rendered = render(view(false));
    fireEvent.change(screen.getByLabelText("草稿"), {
      target: { value: "未发送的普通任务" },
    });
    rendered.rerender(view(true));
    await waitFor(() =>
      expect(screen.getByLabelText("草稿")).toHaveProperty(
        "value",
        `${skillDirective(skill)} `,
      ),
    );
    expect(send).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("草稿"), {
      target: { value: `${skillDirective(skill)} 创建周报智能体` },
    });
    rendered.rerender(view(false));
    expect(screen.getByLabelText("草稿")).toHaveProperty(
      "value",
      "未发送的普通任务",
    );
    rendered.rerender(view(true));
    await waitFor(() =>
      expect(screen.getByLabelText("草稿")).toHaveProperty(
        "value",
        `${skillDirective(skill)} 创建周报智能体`,
      ),
    );
    expect(send).not.toHaveBeenCalled();
    query.clear();
  },
);

test("leaving during first submission releases busy state and still refreshes its owner's list on success", async () => {
  let accept!: (id: string) => void;
  send.mockReturnValue(
    new Promise<string>((resolve) => {
      accept = resolve;
    }),
  );
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const invalidate = vi.spyOn(query, "invalidateQueries");
  const busy = vi.fn();
  const started = vi.fn();
  const view = render(
    <QueryClientProvider client={query}>
      <DraftChat ownerId="alice" onBusyChange={busy} onStarted={started} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "测试消息" },
  });
  fireEvent.click(screen.getByText("发送"));
  expect(busy).toHaveBeenLastCalledWith(true);
  view.unmount();
  expect(busy).toHaveBeenLastCalledWith(false);
  await act(async () => accept("accepted-conversation"));
  expect(invalidate).toHaveBeenCalledWith({
    queryKey: ["conversations", "alice"],
  });
  expect(started).not.toHaveBeenCalled();
  query.clear();
});

test("agent inputs retain separate drafts and send only after the user submits", async () => {
  const query = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  query.setQueryData(["capabilities", "new"], { skills: [] });
  const busy = vi.fn();
  const started = vi.fn();
  function view(agentId: string | null, blank = false) {
    return (
      <QueryClientProvider client={query}>
        <DraftChat
          key={agentId ? agentId + String(blank) : "ordinary"}
          ownerId="alice"
          agent={
            agentId
              ? {
                  id: agentId,
                  name: agentId,
                  description: "",
                  published_version: "version-one",
                  mcp_count: 1,
                  requires_mcp: agentId === "mermaid-agent",
                  blank,
                  tools: [],
                  shareable: false,
                }
              : null
          }
          onBusyChange={busy}
          onStarted={started}
        />
      </QueryClientProvider>
    );
  }
  const rendered = render(view(null));
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "普通任务草稿" },
  });
  rendered.rerender(view("mermaid-agent"));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "绘制流程图" },
  });
  rendered.rerender(view("mermaid-agent", true));
  expect(
    screen.queryByRole("button", { name: "管理 MCP 授权" }),
  ).not.toBeNull();
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  expect(createSender).toHaveBeenLastCalledWith(
    undefined,
    expect.objectContaining({ id: "mermaid-agent", blank: true }),
  );
  fireEvent.change(screen.getByLabelText("草稿"), {
    target: { value: "空白对话专用草稿" },
  });
  rendered.rerender(view("map-agent"));
  expect(screen.queryByRole("button", { name: "管理 MCP 授权" })).toBeNull();
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "");
  rendered.rerender(view(null));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "普通任务草稿");
  rendered.rerender(view("mermaid-agent"));
  expect(screen.getByLabelText("草稿")).toHaveProperty("value", "绘制流程图");
  expect(createSender).toHaveBeenLastCalledWith(
    undefined,
    expect.objectContaining({
      id: "mermaid-agent",
      published_version: "version-one",
    }),
  );
  expect(send).not.toHaveBeenCalled();

  send.mockResolvedValueOnce("mermaid-conversation");
  fireEvent.click(screen.getByText("发送"));
  await waitFor(() =>
    expect(started).toHaveBeenCalledWith("mermaid-conversation"),
  );
  expect(send).toHaveBeenCalledOnce();
  expect(send.mock.calls[0][0]).toBe("绘制流程图");
  query.clear();
});
