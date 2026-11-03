// @vitest-environment jsdom
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { LeaveConfirmation } from "@/components/LeaveConfirmation";
import { SkillLibrary } from "./SkillLibrary";
import { useAuth } from "@/features/auth/useAuth";
vi.mock("@/features/auth/useAuth", () => ({ useAuth: vi.fn() }));
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn(async () => []) }));
afterEach(cleanup);
beforeEach(() => {
  vi.mocked(platformRequest).mockImplementation(async () => []);
});
function page(admin: boolean) {
  vi.mocked(useAuth).mockReturnValue({
    me: { data: { is_superuser: admin } },
  } as ReturnType<typeof useAuth>);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <SkillLibrary />
      <LeaveConfirmation />
    </QueryClientProvider>,
  );
  return client;
}
test("a pending skill list does not briefly expand the import form", async () => {
  let resolve!: (value: unknown) => void;
  vi.mocked(platformRequest).mockImplementation(
    () =>
      new Promise((accept) => {
        resolve = accept;
      }),
  );
  page(true);
  expect(screen.getByText("导入技能").closest("details")?.open).toBe(false);
  await act(async () =>
    resolve([
      {
        id: "one",
        name: "Skill",
        enabled: true,
        source: "upload",
        revision: "v1",
      },
    ]),
  );
  expect(screen.getByText("导入技能").closest("details")?.open).toBe(false);
});

test("a failed skill list is retryable and never masquerades as an empty library", async () => {
  vi.mocked(platformRequest)
    .mockRejectedValueOnce(new Error("技能读取失败"))
    .mockResolvedValue([]);
  page(true);
  await screen.findByText("技能读取失败");
  expect(screen.queryByText("还没有技能")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重新读取" }));
  await screen.findByText("还没有技能");
});
test("ordinary users can browse the public library but have no import controls", async () => {
  page(false);
  expect(await screen.findByText("还没有技能")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "在线导入" })).toBeNull();
  expect(screen.queryByLabelText("上传技能包")).toBeNull();
});
test("administrators get both import entry points", async () => {
  page(true);
  expect(await screen.findByRole("button", { name: "在线导入" })).toBeTruthy();
  expect(screen.getByLabelText("上传技能包")).toBeTruthy();
});

test("unsaved skill content is protected from replacement and navigation", async () => {
  const skill = {
    id: "test-skill",
    name: "test",
    description: "test",
    enabled: true,
    source: "owner/repo",
    revision: "v1",
  };
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path === "/skills"
      ? [skill]
      : {
          ...skill,
          files: { "SKILL.md": btoa("Original") },
          used_by: [],
          definition: { content: "Original" },
        },
  );
  page(true);
  fireEvent.click(await screen.findByRole("button", { name: "编辑" }));
  fireEvent.change(await screen.findByLabelText("文件内容"), {
    target: { value: "Updated" },
  });
  expect(
    (screen.getByRole("button", { name: "从原仓库更新" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  expect(
    (screen.getByLabelText("上传新版技能包") as HTMLInputElement).disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "返回技能库" }));
  expect(screen.getByRole("dialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByDisplayValue("Updated")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "取消修改" }));
  expect(
    (screen.getByRole("button", { name: "从原仓库更新" }) as HTMLButtonElement)
      .disabled,
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "返回技能库" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("background revisions preserve unsaved text; explicit reload rebases, and save failures retain input", async () => {
  const skill = {
    id: "test-skill",
    name: "test",
    description: "test",
    enabled: true,
    source: "upload",
    revision: "v1",
  };
  let detail = {
    ...skill,
    files: { "SKILL.md": btoa("Original") },
    used_by: [],
    definition: { content: "Original" },
  };
  let attempts = 0;
  const writes: unknown[] = [];
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (method === "PUT") {
      writes.push(body);
      if (++attempts === 1) throw new Error("保存失败，请重试。");
      detail = {
        ...detail,
        revision: "v3",
        files: { "SKILL.md": btoa("Merged") },
      };
      return { ...skill, revision: "v3" };
    }
    return path === "/skills" ? [detail] : detail;
  });
  const client = page(true);
  fireEvent.click(await screen.findByRole("button", { name: "编辑" }));
  fireEvent.change(await screen.findByLabelText("文件内容"), {
    target: { value: "Local" },
  });
  detail = { ...detail, revision: "v2", files: { "SKILL.md": btoa("Remote") } };
  await act(async () => {
    await client.invalidateQueries({ queryKey: ["skill"] });
  });
  expect(await screen.findByText(/此技能已在别处更新/)).toBeTruthy();
  expect(screen.getByDisplayValue("Local")).toBeTruthy();
  expect(
    (screen.getByRole("button", { name: "保存修改" }) as HTMLButtonElement)
      .disabled,
  ).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "放弃修改，加载新版" }));
  expect(screen.getByDisplayValue("Remote")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("文件内容"), {
    target: { value: "Merged" },
  });
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByText("保存失败，请重试。")).toBeTruthy();
  expect(screen.getByDisplayValue("Merged")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  expect(await screen.findByText("修改已保存。")).toBeTruthy();
  expect(writes).toEqual([
    { path: "SKILL.md", content: "Merged", revision: "v2" },
    { path: "SKILL.md", content: "Merged", revision: "v2" },
  ]);
  await waitFor(() => expect(screen.queryByText(/有未保存的修改/)).toBeNull());
  expect(screen.getByDisplayValue("Merged")).toBeTruthy();
});
