// @vitest-environment jsdom
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { platformRequest } from "@/lib/platform";
import {
  ConversationGraphProvider,
  useConversationGraph,
} from "./ConversationGraph";
import type { AgentGraph } from "./model";
import { observeStream } from "./stream";

vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
vi.mock("./stream", () => ({ observeStream: vi.fn(() => Promise.resolve()) }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function graph(conversationId: string, id: string): AgentGraph {
  return {
    nodes: [],
    edges: [],
    calls: [
      {
        id,
        conversation_id: conversationId,
        root_id: id,
        kind: "chat",
        parent_id: null,
        session_id: `${conversationId}-session`,
        session_legacy: false,
        agent_id: null,
        version_id: null,
        name: "智能体",
        prompt: "请求",
        status: "running",
        activity: "running",
        worker_attached: true,
        created_at: "2026-11-03T00:00:00Z",
        finished_at: null,
        error: null,
        sandbox_requested: false,
        revision: 1,
      },
    ],
  };
}

function Reader({
  conversationId,
  name,
}: {
  conversationId: string;
  name: string;
}) {
  const feed = useConversationGraph(conversationId, true);
  return (
    <output aria-label={name}>
      {feed.data.calls.map((call) => call.id).join(",") || "empty"}
    </output>
  );
}

function Workspace({
  conversationId,
  details = true,
  active = true,
}: {
  conversationId: string;
  details?: boolean;
  active?: boolean;
}) {
  return (
    <ConversationGraphProvider conversationId={conversationId} active={active}>
      <Reader conversationId={conversationId} name="chat" />
      {details && <Reader conversationId={conversationId} name="details" />}
    </ConversationGraphProvider>
  );
}

test("opening and closing details shares one live graph connection with chat", async () => {
  vi.mocked(platformRequest).mockResolvedValue(graph("one", "initial"));
  const view = render(<Workspace conversationId="one" details={false} />);
  await waitFor(() => expect(observeStream).toHaveBeenCalledOnce());
  const [path, stream] = vi.mocked(observeStream).mock.calls[0];
  expect(path).toBe("/api/conversations/one/graph/events");
  expect(platformRequest).toHaveBeenCalledOnce();
  view.rerender(<Workspace conversationId="one" />);
  expect(platformRequest).toHaveBeenCalledOnce();
  expect(observeStream).toHaveBeenCalledOnce();
  act(() =>
    stream.message({
      event: "graph",
      id: "",
      data: JSON.stringify(graph("one", "live-update")),
    }),
  );
  expect(screen.getByLabelText("chat").textContent).toBe("live-update");
  expect(screen.getByLabelText("details").textContent).toBe("live-update");
  view.rerender(<Workspace conversationId="one" details={false} />);
  expect(stream.signal.aborted).toBe(false);
  expect(screen.getByLabelText("chat").textContent).toBe("live-update");
  view.unmount();
  expect(stream.signal.aborted).toBe(true);
});

test("changing conversation clears both readers before the new graph response arrives", async () => {
  let resolveNext!: (value: AgentGraph) => void;
  vi.mocked(platformRequest)
    .mockResolvedValueOnce(graph("one", "private-old-task"))
    .mockImplementationOnce(
      () =>
        new Promise<AgentGraph>((resolve) => {
          resolveNext = resolve;
        }),
    );
  const view = render(<Workspace conversationId="one" />);
  await waitFor(() => expect(observeStream).toHaveBeenCalledOnce());
  const oldStream = vi.mocked(observeStream).mock.calls[0][1];
  expect(screen.getByLabelText("chat").textContent).toBe("private-old-task");
  view.rerender(<Workspace conversationId="two" />);
  expect(oldStream.signal.aborted).toBe(true);
  expect(screen.getByLabelText("chat").textContent).toBe("empty");
  expect(screen.getByLabelText("details").textContent).toBe("empty");
  // Even a callback already queued by the old transport cannot publish into the
  // newly keyed provider while its new response is still pending.
  act(() =>
    oldStream.message({
      event: "graph",
      id: "",
      data: JSON.stringify(graph("one", "late-private-task")),
    }),
  );
  expect(screen.getByLabelText("chat").textContent).toBe("empty");
  expect(screen.getByLabelText("details").textContent).toBe("empty");
  await act(async () => resolveNext(graph("two", "new-task")));
  await waitFor(() => expect(observeStream).toHaveBeenCalledTimes(2));
  expect(screen.getByLabelText("chat").textContent).toBe("new-task");
  expect(screen.getByLabelText("details").textContent).toBe("new-task");
  expect(vi.mocked(observeStream).mock.calls[1][0]).toBe(
    "/api/conversations/two/graph/events",
  );
  expect(platformRequest).toHaveBeenCalledTimes(2);
});

test("an inactive provider prevents consumer fallbacks from opening connections", async () => {
  vi.mocked(platformRequest).mockResolvedValue(graph("one", "task"));
  const view = render(<Workspace conversationId="one" active={false} />);
  expect(platformRequest).not.toHaveBeenCalled();
  expect(observeStream).not.toHaveBeenCalled();
  view.rerender(<Workspace conversationId="one" />);
  await waitFor(() => expect(observeStream).toHaveBeenCalledOnce());
  const stream = vi.mocked(observeStream).mock.calls[0][1];
  view.rerender(<Workspace conversationId="one" active={false} />);
  expect(stream.signal.aborted).toBe(true);
  expect(platformRequest).toHaveBeenCalledOnce();
  expect(observeStream).toHaveBeenCalledOnce();
});

test("a standalone reader owns one fallback connection and aborts it on unmount", async () => {
  vi.mocked(platformRequest).mockResolvedValue(graph("standalone", "task"));
  const view = render(<Reader conversationId="standalone" name="reader" />);
  await waitFor(() => expect(observeStream).toHaveBeenCalledOnce());
  expect(screen.getByLabelText("reader").textContent).toBe("task");
  const [path, stream] = vi.mocked(observeStream).mock.calls[0];
  expect(path).toBe("/api/conversations/standalone/graph/events");
  expect(platformRequest).toHaveBeenCalledOnce();
  view.unmount();
  expect(stream.signal.aborted).toBe(true);
});
