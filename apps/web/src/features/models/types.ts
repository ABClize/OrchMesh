export type Profile = {
  key: string;
  name: string;
  id: string;
  base_url: string;
  api: string;
  provider: string;
  resolved_provider?: string;
  thinking_format: string | null;
  reasoning_efforts: Record<string, string | null> | null;
  supported_efforts: string[];
  context_window?: number | null;
  max_output_tokens?: number | null;
  has_key?: boolean;
};
export type Search = {
  api: "dashscope" | "anthropic-messages";
  base_url: string;
  model: string;
  has_key: boolean;
  enabled: boolean;
  revision: string;
  status: string;
};
export type Catalog = {
  models: Profile[];
  default: string;
  revision: string;
  providers?: Pick<Profile, "key" | "name" | "api" | "base_url">[];
  runtime?: { label: string; value: string; source: string }[];
  search?: Search;
};
export type Probe = { ok: boolean; efforts: { id: string; label: string }[] };
export const effortNames: Record<string, string> = {
  off: "关闭",
  low: "低",
  medium: "中",
  high: "高",
  max: "最高",
  xhigh: "极高",
  minimal: "极低",
};
