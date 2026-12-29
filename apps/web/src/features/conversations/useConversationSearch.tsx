import { useState, type Ref } from "react";
import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { components } from "@/lib/api-schema";
import { platformRequest } from "@/lib/platform";

type Conversation = components["schemas"]["ConversationRead"];

export function useConversationSearch(
  ownerId: string,
  conversations: Conversation[],
  archived: boolean,
  inputRef?: Ref<HTMLInputElement>,
) {
  const [value, setValue] = useState("");
  const [submitted, setSubmitted] = useState("");
  const search = value.trim();
  const results = useQuery({
    queryKey: ["conversations", ownerId, "search", archived, submitted],
    enabled: !!submitted,
    gcTime: 0,
    queryFn: ({ signal }) =>
      platformRequest<Record<string, string | null>>(
        "/conversations/search",
        "POST",
        { query: submitted, archived, include_snippets: true },
        signal,
      ),
  });
  const matches = new Map(
    Object.entries(results.isError ? {} : (results.data ?? {})),
  );
  const emptyMessage = !submitted
    ? "标题无匹配，回车搜正文"
    : results.isError
      ? null
      : archived
        ? "没有匹配的归档对话"
        : "没有匹配的对话";
  const title = search.toLocaleLowerCase();
  const rows = conversations.filter(
    (row) =>
      row.archived === archived &&
      (row.title.toLocaleLowerCase().includes(title) ||
        row.trial_name?.toLocaleLowerCase().includes(title) ||
        matches.has(row.id)),
  );
  const field = (
    <form
      className={
        archived
          ? "conversation-search min-w-40 flex-1 sm:max-w-sm"
          : "conversation-search"
      }
      onSubmit={(event) => {
        event.preventDefault();
        if (!search || results.isFetching) return;
        if (submitted === search) void results.refetch();
        else setSubmitted(search);
      }}
    >
      <Search aria-hidden="true" />
      <Input
        ref={inputRef}
        aria-label={archived ? "搜索已归档对话" : "搜索对话"}
        placeholder="搜索对话"
        title="搜索标题，回车搜正文"
        value={value}
        maxLength={256}
        className={search ? "pr-16" : undefined}
        onChange={(event) => {
          setValue(event.target.value);
          setSubmitted("");
        }}
      />
      {search && (
        <Button
          type="submit"
          variant="secondary"
          size="xs"
          className="absolute top-1.5 right-1.5"
          disabled={results.isFetching}
        >
          {results.isFetching ? "搜索中" : "搜正文"}
        </Button>
      )}
      {results.isError && (
        <p role="alert" className="mt-1 text-xs text-destructive">
          正文搜索失败，仅显示标题匹配。请重试。
        </p>
      )}
    </form>
  );
  return {
    search,
    rows,
    field,
    searching: results.isFetching,
    matches,
    emptyMessage,
  };
}
