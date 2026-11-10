// @vitest-environment jsdom
import "@testing-library/jest-dom/vitest";
import { afterEach, expect, test, vi } from "vitest";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { MySkills, SkillReviews } from "./SkillAuthoring";
import { savedSkill } from "./SkillDraftCard";
vi.mock("@/lib/platform", () => ({ platformRequest: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});
const files = {
  "SKILL.md": btoa("---\nname: proof\ndescription: proof\n---\nFROZEN_PROOF"),
};
function page(view: React.ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(<QueryClientProvider client={client}>{view}</QueryClientProvider>);
  return client;
}

test.each([false, true])(
  "remote file removal preserves real edits only (edited: %s)",
  async (edited) => {
    const draftFiles: Record<string, string> = {
      ...files,
      "notes.md": btoa("Original notes"),
    };
    let draft = {
      id: "d1",
      name: "proof",
      version: 1,
      revision: "v1",
      files: draftFiles,
      status: "draft",
      pending_id: null,
      submissions: [],
    };
    vi.mocked(platformRequest).mockImplementation(async (path) =>
      path === "/skill-authoring/drafts" ? [draft] : draft,
    );
    const client = page(<MySkills initialId="d1" />);
    fireEvent.click(await screen.findByText(/查看与编辑文件/));
    fireEvent.change(screen.getByLabelText("草稿文件"), {
      target: { value: "notes.md" },
    });
    expect(screen.getByLabelText("文件内容")).toHaveValue("Original notes");
    if (edited)
      fireEvent.change(screen.getByLabelText("文件内容"), {
        target: { value: "Local notes" },
      });
    draft = { ...draft, version: 2, revision: "v2", files };
    await act(async () => {
      await client.invalidateQueries({ queryKey: ["skill-draft"] });
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    if (edited) {
      expect(screen.getByLabelText("草稿文件")).toHaveValue("notes.md");
      expect(screen.getByLabelText("文件内容")).toHaveValue("Local notes");
      expect(screen.getByText(/当前文字已保留/)).toBeVisible();
      expect(screen.getByRole("button", { name: "保存修改" })).toBeDisabled();
    } else {
      expect(screen.getByLabelText("草稿文件")).toHaveValue("SKILL.md");
      expect(screen.getByLabelText("文件内容")).toHaveValue(
        atob(files["SKILL.md"]),
      );
      expect(screen.queryByText(/当前文字已保留/)).toBeNull();
      expect(screen.getByRole("button", { name: "提交审核" })).toBeEnabled();
      fireEvent.change(screen.getByLabelText("添加文本资源"), {
        target: { value: "empty.md" },
      });
      fireEvent.click(screen.getByRole("button", { name: "添加文件" }));
      expect(screen.getByRole("button", { name: "保存修改" })).toBeEnabled();
      expect(screen.getByRole("button", { name: "提交审核" })).toBeDisabled();
    }
    client.clear();
  },
);
test("only a successful structured save receipt can identify a skill card", () => {
  expect(savedSkill("I saved your skill as proof")).toBeNull();
  expect(
    savedSkill([
      {
        type: "text",
        text: JSON.stringify({
          kind: "orchmesh.skill-draft",
          draft_id: "d1",
          name: "proof",
          version: 2,
        }),
      },
    ]),
  ).toEqual({
    kind: "orchmesh.skill-draft",
    draft_id: "d1",
    name: "proof",
    version: 2,
  });
  expect(
    savedSkill(
      JSON.stringify({ kind: "orchmesh.skill-draft", draft_id: "d1" }),
    ),
  ).toBeNull();
});
test("review failures preserve the reason and frozen snapshot for retry", async () => {
  let attempts = 0;
  const submission = {
    id: "s1",
    name: "proof",
    author: "author@example.com",
    version: 2,
    revision: "frozen-revision",
    status: "pending",
    files,
    base_files: {},
  };
  vi.mocked(platformRequest).mockImplementation(async (path, method, body) => {
    if (method === "POST") {
      attempts++;
      expect(body).toEqual({ decision: "reject", reason: "请补充示例" });
      if (attempts === 1) throw new Error("审核服务暂时不可用");
      return {};
    }
    return path.endsWith("/s1") ? submission : attempts > 1 ? [] : [submission];
  });
  page(<SkillReviews />);
  fireEvent.click(await screen.findByRole("button", { name: "查看申请" }));
  expect(await screen.findByText(/FROZEN_PROOF/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "退回修改" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("审核说明（退回必填）"), {
    target: { value: "请补充示例" },
  });
  fireEvent.click(screen.getByRole("button", { name: "退回修改" }));
  expect(await screen.findByText("审核服务暂时不可用")).toBeInTheDocument();
  expect(screen.getByLabelText("审核说明（退回必填）")).toHaveValue(
    "请补充示例",
  );
  expect(screen.getByText(/FROZEN_PROOF/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "退回修改" }));
  expect(await screen.findByText("暂无待审核技能。")).toBeInTheDocument();
});
test("unsaved draft edits block submitting; stale save errors retain the edited text", async () => {
  const draft = {
    id: "d1",
    name: "proof",
    version: 2,
    revision: "v2",
    files,
    status: "draft",
    pending_id: null,
    submissions: [],
  };
  vi.mocked(platformRequest).mockImplementation(async (_path, method) => {
    if (method === "PUT") throw new Error("草稿已更新，请重新读取");
    return draft;
  });
  page(<MySkills initialId="d1" />);
  fireEvent.click(await screen.findByText(/查看与编辑文件/));
  const editor = screen.getByLabelText("文件内容");
  fireEvent.change(editor, { target: { value: "unsaved content" } });
  expect(screen.getByRole("button", { name: "提交审核" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "删除技能" })).toBeDisabled();
  expect(
    screen.queryByRole("button", { name: "试用" }),
  ).not.toBeInTheDocument();
  expect(screen.queryByText(/试用记录/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
  await screen.findByText("草稿已更新，请重新读取");
  expect(editor).toHaveValue("unsaved content");
});

test("deleting an authored skill confirms pending withdrawal and retains failures for retry", async () => {
  let attempts = 0;
  const draft = {
    id: "own-draft",
    name: "Own deletion proof",
    description: "Private creation",
    revision: "frozen",
    version: 3,
    status: "pending",
    pending_id: "submission",
    public_skill_id: "published-remains",
    submissions: [],
    files,
  };
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (method === "DELETE") {
      attempts++;
      if (attempts === 1) throw new Error("草稿已更新，请重新读取后再删除");
      return { status: "deleted" };
    }
    if (path === "/skill-installations") return [];
    return attempts > 1 ? [] : [draft];
  });
  page(<MySkills />);
  const button = await screen.findByRole("button", { name: "删除" });
  fireEvent.click(button);
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "待审核提交会一并撤回",
  );
  expect(screen.getByRole("alertdialog")).toHaveTextContent(
    "已经发布的公共版本",
  );
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  expect(attempts).toBe(0);
  fireEvent.click(button);
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("草稿已更新");
  expect(screen.getByRole("alertdialog")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
  expect(await screen.findByText("已删除 Own deletion proof。")).toBeVisible();
  expect(screen.queryByRole("alertdialog")).toBeNull();
  expect(screen.queryByRole("button", { name: "删除" })).toBeNull();
  expect(platformRequest).toHaveBeenCalledWith(
    "/skill-authoring/drafts/own-draft?version=3",
    "DELETE",
  );
});

test("my skills uses a ZIP picker and exposes submit without opening the editor", async () => {
  const draft = {
    id: "generated-draft-id",
    name: "Generated proof",
    description: "Generated by OrchMesh",
    status: "draft",
    revision: "private-content-hash",
    version: 1,
    pending_id: null,
    submissions: [],
    files,
  };
  vi.mocked(platformRequest).mockImplementation(async (path, method) => {
    if (path === "/skill-installations") return [];
    if (method === "POST") return draft;
    return path.endsWith("/drafts") ? [draft] : draft;
  });
  page(<MySkills />);
  expect(
    await screen.findByRole("button", { name: "让 OrchMesh 创建" }),
  ).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "新建技能草稿" }),
  ).not.toBeInTheDocument();
  const upload = screen.getByLabelText("上传 ZIP");
  expect(upload).toHaveAttribute("accept", ".zip");
  expect(upload).not.toBeVisible();
  expect(await screen.findByRole("button", { name: "提交审核" })).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "试用" }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByText(/private-content-hash|generated-draft-id/),
  ).not.toBeInTheDocument();
  fireEvent.change(upload, {
    target: { files: [new File(["not a zip"], "SKILL.md")] },
  });
  expect(
    await screen.findByText("请上传 ZIP 格式的完整技能包。"),
  ).toBeVisible();
  expect(
    vi
      .mocked(platformRequest)
      .mock.calls.filter(([, method]) => method === "POST"),
  ).toHaveLength(0);
  fireEvent.change(upload, {
    target: {
      files: [
        new File(["zip bytes"], "proof.zip", { type: "application/zip" }),
      ],
    },
  });
  expect(await screen.findByText(/查看与编辑文件/)).toBeVisible();
  expect(screen.getByLabelText("文件内容")).not.toBeVisible();
  expect(screen.getByRole("button", { name: "提交审核" })).toBeVisible();
  expect(screen.getByRole("button", { name: "更新 ZIP" })).toBeVisible();
  expect(
    screen.queryByRole("button", { name: "试用" }),
  ).not.toBeInTheDocument();
  const call = vi
    .mocked(platformRequest)
    .mock.calls.find(
      ([path, method]) => path.endsWith("/upload") && method === "POST",
    );
  expect(call?.[2]).toBeInstanceOf(FormData);
});
