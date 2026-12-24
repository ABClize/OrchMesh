// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Library } from "@/features/platform/Library";
import { ModelSettings } from "@/features/models/ModelSettings";
import { PromptSettings } from "@/features/settings/PromptSettings";
import { ArchivedConversations } from "@/features/conversations/ArchivedConversations";
import { LoadingObservation } from "@/features/observation/Feedback";

vi.mock("@/lib/platform", () => ({
  platformRequest: vi.fn(() => new Promise(() => {})),
}));
const clients: QueryClient[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
  vi.useRealTimers();
});

const surfaces = [
  [
    "agent library",
    <Library ownerId="alice" onUnauthorized={vi.fn()} onStart={vi.fn()} />,
  ],
  ["model settings", <ModelSettings />],
  ["prompt settings", <PromptSettings />],
  ["observation", <LoadingObservation />],
  [
    "archived conversations",
    <ArchivedConversations
      ownerId="owner"
      conversations={[]}
      loading
      failed={false}
      onRetry={vi.fn()}
      onOpen={vi.fn()}
      onDeleted={vi.fn()}
    />,
  ],
] as const;

test.each(surfaces)(
  "%s avoids an immediate skeleton flash but still announces a slow read",
  (_name, surface) => {
    vi.useFakeTimers();
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    clients.push(client);
    const mounted = render(
      <QueryClientProvider client={client}>{surface}</QueryClientProvider>,
    );
    expect(
      mounted.container.querySelector('[data-slot="skeleton"]'),
    ).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    act(() => vi.advanceTimersByTime(200));
    expect(screen.getByRole("status")).toBeVisible();
    mounted.unmount();
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.queryByRole("status")).toBeNull();
  },
);
