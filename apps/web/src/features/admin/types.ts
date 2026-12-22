export type Row = {
  id: string;
  revision?: number;
  email?: string;
  is_active?: boolean;
  is_superuser?: boolean;
  name?: string;
  description?: string;
  published_version?: string | null;
  owner?: string;
  status?: string;
  created_at?: string;
  can_delete?: boolean;
  delete_block_reason?: string | null;
  draft_skills?: string[];
  published_skills?: string[];
};
export type Overview = {
  counts: Record<string, number>;
};
