// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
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
  vi.clearAllMocks();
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
async function openSkillMenu() {
  const trigger = await screen.findByRole("button", { name: /的更多操作$/ });
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  await screen.findByRole("menu");
  return trigger;
}
async function editSkill() {
  await openSkillMenu();
  fireEvent.click(await screen.findByRole("menuitem", { name: "编辑" }));
}
test("administrators can inspect built-ins but cannot edit, replace, disable or delete them", async () => {
  const skill = {
    id: "builtin",
    name: "agent-creator",
    description: "Built in",
    source: "OrchMesh",
    builtin: true,
    installed: true,
    enabled: true,
    revision: "v1",
    used_by: [],
    files: { "SKILL.md": btoa("Read only instructions") },
    definition: { content: "Read only instructions", warnings: [] },
  };
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path === "/skills" ? [skill] : skill,
  );
  page(true);
  fireEvent.click(await screen.findByRole("button", { name: "查看" }));
  const content = await screen.findByLabelText("文件内容");
  expect(content).toBeVisible();
  expect(content).toHaveValue("Read only instructions");
  expect(content).toHaveAttribute("readonly");
  expect(
    screen.queryByRole("button", { name: /删除|保存修改|停用|从原仓库更新/ }),
  ).toBeNull();
  expect(screen.queryByLabelText("上传替换技能包")).toBeNull();
});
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

test("adding and removing a personal skill preserves its public catalog entry", async () => {
  let installed = false;
  const skill = {
    id: "personal-skill",
    name: "Personal install proof",
    description: "Public source remains available",
    enabled: true,
    source: "upload",
    revision: "v1",
  };
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (path === "/skill-installations/personal-skill") {
      installed = method === "PUT";
      return {};
    }
    if (path === "/skills") return [{ ...skill, installed }];
    if (path === "/skills/personal-skill")
      return {
        ...skill,
        files: { "SKILL.md": btoa("Installed content") },
        definition: { content: "Installed content" },
        used_by: [],
      };
    if (path === "/skill-authoring/drafts") return [];
    if (path === "/skill-installations")
      return installed
        ? [{ ...skill, deleted: false, installed_at: "today", used_by: [] }]
        : [];
    return {};
  });
  const client = page(false);
  client.setQueryData(["capabilities", "new"], { skills: [] });
  fireEvent.click(
    await screen.findByRole("button", { name: "添加到我的技能" }),
  );
  expect(await screen.findByRole("button", { name: "已添加" })).toBeDisabled();
  expect(client.getQueryState(["capabilities", "new"])?.isInvalidated).toBe(
    true,
  );
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的技能" }), {
    button: 0,
    ctrlKey: false,
  });
  fireEvent.click(await screen.findByRole("button", { name: "查看" }));
  expect(await screen.findByLabelText("文件内容")).toHaveValue(
    "Installed content",
  );
  fireEvent.click(screen.getByRole("button", { name: "返回我的技能" }));
  expect(screen.getByRole("tab", { name: "我的技能" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  fireEvent.click(await screen.findByRole("button", { name: "移除" }));
  fireEvent.click(screen.getByRole("button", { name: "确认移除" }));
  await screen.findByText(/已从我的技能移除 Personal install proof/);
  fireEvent.mouseDown(screen.getByRole("tab", { name: "公共技能" }), {
    button: 0,
    ctrlKey: false,
  });
  expect(await screen.findByText("Personal install proof")).toBeVisible();
  expect(
    await screen.findByRole("button", { name: "添加到我的技能" }),
  ).toBeEnabled();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "DELETE"),
  ).toEqual([["/skill-installations/personal-skill", "DELETE"]]);
});
test("administrators get both import entry points", async () => {
  page(true);
  expect(await screen.findByRole("button", { name: "在线导入" })).toBeTruthy();
  expect(screen.getByLabelText("上传技能包")).toBeTruthy();
});

const deletable = {
  id: "delete-skill",
  name: "Deletable Skill",
  description: "Deletion check",
  enabled: true,
  source: "upload",
  revision: "revision-1",
};

test.each([false, true])(
  "only an explicit emergency disable stops task groups (%s)",
  async (emergency) => {
    let enabled = true;
    vi.mocked(platformRequest).mockImplementation(
      async (path, method, body) => {
        if (method === "PUT") {
          enabled = (body as { enabled: boolean }).enabled;
          return path.endsWith("?emergency=true") ? { stopping: 4 } : {};
        }
        if (path === "/skills") return [{ ...deletable, enabled }];
        return {
          ...deletable,
          enabled,
          files: { "SKILL.md": btoa("Original") },
          used_by: [],
          definition: { content: "Original" },
        };
      },
    );
    page(true);
    await editSkill();
    fireEvent.click(await screen.findByText("启用与停用"));
    expect(screen.getByText(/不会立即中断正在运行的命令/)).toBeVisible();
    const option = screen.getByRole("checkbox", { name: /紧急撤权/ });
    expect(option).not.toBeChecked();
    expect(option).toHaveAccessibleDescription(/所有用户.*整组/);
    if (emergency) fireEvent.click(option);
    expect(enabled).toBe(true);
    fireEvent.click(
      screen.getByRole("button", {
        name: emergency ? "停用技能并停止任务" : "停用技能",
      }),
    );
    expect(await screen.findByText(/技能已停用/)).toBeVisible();
    expect(platformRequest).toHaveBeenCalledWith(
      "/skills/delete-skill/state" + (emergency ? "?emergency=true" : ""),
      "PUT",
      { enabled: false, revision: "revision-1" },
    );
    if (emergency)
      expect(screen.getByText(/已请求停止 4 组任务/)).toBeVisible();
    expect(screen.queryByRole("checkbox", { name: /紧急撤权/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "重新启用" }));
    expect(await screen.findByText("技能已启用。")).toBeVisible();
    expect(platformRequest).toHaveBeenCalledWith(
      "/skills/delete-skill/state",
      "PUT",
      { enabled: true, revision: "revision-1" },
    );
    expect(
      screen.getByRole("checkbox", { name: /紧急撤权/ }),
    ).not.toBeChecked();
  },
);

test("skill deletion supports cancel, retains server errors, and updates the library only after success", async () => {
  let removed = false;
  let attempts = 0;
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "DELETE") {
      if (++attempts === 1) throw new Error("请先解除智能体草稿中的绑定。");
      removed = true;
      return { status: "deleted" };
    }
    return removed ? [] : [deletable];
  });
  page(true);
  const button = await openSkillMenu();
  expect(screen.queryByRole("button", { name: "删除" })).toBeNull();
  fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
  expect(screen.getByRole("alertdialog")).toHaveTextContent("Deletable Skill");
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  expect(attempts).toBe(0);
  expect(button).toHaveFocus();
  await openSkillMenu();
  fireEvent.click(screen.getByRole("menuitem", { name: "删除" }));
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("先解除");
  expect(screen.getByRole("alertdialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await screen.findByText("技能已删除。");
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(await screen.findByText("还没有技能")).toBeTruthy();
  expect(platformRequest).toHaveBeenCalledWith(
    "/skills/delete-skill?revision=revision-1",
    "DELETE",
  );
});

test("detail deletion protects unsaved input and returns to the list without rereading the deleted detail", async () => {
  let removed = false;
  let detailReads = 0;
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "DELETE") {
      removed = true;
      return { status: "deleted" };
    }
    if (path === "/skills") return removed ? [] : [deletable];
    detailReads++;
    if (removed) throw new Error("不应重新读取已删除的详情");
    return {
      ...deletable,
      files: { "SKILL.md": btoa("Original") },
      used_by: [],
      definition: { content: "Original" },
    };
  });
  const client = page(true);
  await editSkill();
  fireEvent.change(await screen.findByLabelText("文件内容"), {
    target: { value: "Unsaved" },
  });
  expect(screen.getByRole("button", { name: "删除技能" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "取消修改" }));
  fireEvent.click(screen.getByRole("button", { name: "删除技能" }));
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  await screen.findByText("技能已删除。");
  expect(screen.queryByRole("button", { name: "返回技能库" })).toBeNull();
  await act(() => client.invalidateQueries({ queryKey: ["skill"] }));
  expect(detailReads).toBe(1);
  expect(screen.queryByRole("alert")).toBeNull();
});

test("ordinary readers have no deletion control in either the library or detail", async () => {
  vi.mocked(platformRequest).mockImplementation(async (path) =>
    path === "/skills"
      ? [deletable]
      : {
          ...deletable,
          files: { "SKILL.md": btoa("Original") },
          used_by: [],
          definition: { content: "Original" },
        },
  );
  page(false);
  fireEvent.click(await screen.findByRole("button", { name: "查看" }));
  expect(await screen.findByLabelText("文件内容")).toHaveValue("Original");
  expect(screen.queryByRole("button", { name: /删除/ })).toBeNull();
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
  await editSkill();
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
  fireEvent.mouseDown(screen.getByRole("tab", { name: "我的技能" }), {
    button: 0,
    ctrlKey: false,
  });
  expect(screen.getByRole("dialog")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "继续编辑" }));
  expect(screen.getByRole("tab", { name: "公共技能" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  expect(screen.getByDisplayValue("Updated")).toBeTruthy();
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
  await editSkill();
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
