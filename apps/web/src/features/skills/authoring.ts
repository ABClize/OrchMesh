export type Submission = {
  id: string;
  draft_id: string;
  revision: string;
  version: number;
  status: string;
  reason: string;
  created_at: string;
  reviewed_at: string | null;
  base_revision: string | null;
  published_skill_id: string | null;
};
export type Trial = {
  prompt?: string;
  output?: string;
  task_id: string;
  conversation_id: string;
  status: string;
  revision: string;
  version: number;
};
export type Draft = {
  id: string;
  owner_id: string;
  name: string;
  description: string;
  revision: string;
  version: number;
  status: string;
  pending_id: string | null;
  public_skill_id: string | null;
  submissions: Submission[];
  files: Record<string, string>;
  trials: Trial[];
};
export type Submitted = Submission & {
  name: string;
  author: string;
  description?: string;
  files: Record<string, string>;
  base_files: Record<string, string>;
  trials: Trial[];
};
export const statusLabels: Record<string, string> = {
  draft: "私有草稿",
  pending: "待审核",
  approved: "已发布",
  rejected: "退回修改",
  withdrawn: "已撤回",
};
export function openSkillDraft(id: string) {
  window.dispatchEvent(new CustomEvent("orchmesh:skill-draft", { detail: id }));
}
export function openSkillTrial(id: string) {
  window.dispatchEvent(new CustomEvent("orchmesh:skill-trial", { detail: id }));
}

export function openSkillCreator() {
  window.dispatchEvent(new Event("orchmesh:skill-creator"));
}
