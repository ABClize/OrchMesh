// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  renderHook,
  act,
} from "@testing-library/react";
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  useExternalStoreRuntime,
  type ThreadMessage,
} from "@assistant-ui/react";
import { CapabilityTriggers } from "./CapabilityPicker";
import { nativeSkillText, skillDirective } from "./skillTokens";
import {
  CapabilityContext,
  selectedCapabilities,
  useSkillSelection,
  type SkillChoice,
} from "./capabilities";
const skill = {
  id: "private-id",
  revision: "selected-private-version",
  name: "proof",
  description: "Owner's private proof",
  kind: "draft" as const,
  category: "我的草稿",
};
afterEach(() => {
  cleanup();
  localStorage.clear();
});
function Picker({
  selected,
  choices = [skill],
}: {
  selected: (item: SkillChoice) => void;
  choices?: SkillChoice[];
}) {
  const messages: ThreadMessage[] = [];
  const runtime = useExternalStoreRuntime({
    messages,
    onNew: async () => {},
  });
  return (
    <CapabilityContext.Provider
      value={{
        choices: { skills: choices },
        loading: false,
        failed: false,
        selectSkill: selected,
      }}
    >
      <AssistantRuntimeProvider runtime={runtime}>
        <ComposerPrimitive.TriggerPopoverRoot>
          <ComposerPrimitive.Root>
            <CapabilityTriggers />
            <ComposerPrimitive.Input aria-label="输入消息" />
          </ComposerPrimitive.Root>
        </ComposerPrimitive.TriggerPopoverRoot>
      </AssistantRuntimeProvider>
    </CapabilityContext.Provider>
  );
}
test("slash choosing a skill inserts an identity-bearing directive", async () => {
  const selected = vi.fn();
  render(<Picker selected={selected} />);
  const input = screen.getByLabelText("输入消息");
  fireEvent.focus(input);
  fireEvent.change(input, {
    target: { value: "/", selectionStart: 1, selectionEnd: 1 },
  });
  fireEvent.select(input);
  const option = await screen.findByRole("option", { name: /\/proof/ });
  fireEvent.click(option);
  expect(input).toHaveValue(`${skillDirective(skill)} `);
  expect(selected).toHaveBeenCalledWith(skill);
  expect(
    screen.queryByRole("button", { name: /选择 MCP/ }),
  ).not.toBeInTheDocument();
});
test.each(["agent-creator", "skill-creator"])(
  "picker selects the published %s even with a same-name draft",
  async (name) => {
    const draft = { ...skill, name };
    const builtin = {
      ...draft,
      kind: "published" as const,
      id: name === "skill-creator" ? "catalog-uuid" : `builtin:${name}`,
      revision: "published-version",
      description: "Built-in creator",
    };
    const selected = vi.fn();
    render(<Picker selected={selected} choices={[draft, builtin]} />);
    const input = screen.getByLabelText<HTMLTextAreaElement>("输入消息");
    fireEvent.focus(input);
    fireEvent.change(input, {
      target: { value: "/", selectionStart: 1, selectionEnd: 1 },
    });
    fireEvent.select(input);
    expect(await screen.findByText(skill.description)).toBeVisible();
    const label =
      name === "skill-creator" ? /创建或改进技能/ : /Built-in creator/;
    fireEvent.click(await screen.findByRole("option", { name: label }));
    expect(selected).toHaveBeenCalledWith(builtin);
    expect(nativeSkillText(input.value)).toBe(`/${name} `);
    expect(
      selectedCapabilities(input.value, { skills: [draft] }).skills,
    ).toEqual([
      expect.objectContaining({
        kind: "published",
        id: builtin.id,
        revision: builtin.revision,
      }),
    ]);
  },
);
test("skills use the slash gesture without a separate composer button", () => {
  render(<Picker selected={vi.fn()} />);
  expect(screen.queryByText("选择技能")).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "选择技能（/）" }),
  ).not.toBeInTheDocument();
  expect(screen.getByLabelText("输入消息")).toHaveValue("");
});
test("chosen private versions survive reload and remain isolated by owner", () => {
  const first = renderHook(() => useSkillSelection("owner", "chat"));
  act(() => first.result.current[1]([skill]));
  first.unmount();
  const restored = renderHook(() => useSkillSelection("owner", "chat"));
  expect(restored.result.current[0]).toEqual([skill]);
  const other = renderHook(() => useSkillSelection("another", "chat"));
  expect(other.result.current[0]).toEqual([]);
  expect(
    selectedCapabilities("without a gesture", { skills: [skill] }),
  ).toEqual({ skills: [] });
  expect(selectedCapabilities("/proof use it", { skills: [skill] })).toEqual({
    skills: [skill],
  });
});
