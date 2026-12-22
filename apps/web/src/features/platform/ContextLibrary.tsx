import { useRef, useState } from "react";
import { LoadingNotice } from "@/components/loading-notice";
import { Search, Trash2, Upload } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { PageHeader } from "@/components/page-header";
import { ResourceEmpty } from "@/components/resource-empty";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
} from "@/components/ui/dialog";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ContextEditor } from "./ContextEditor";
import { platformRequest } from "@/lib/platform";
import { useCatalogAction, type ContextItem } from "./catalog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Field, FieldLabel } from "@/components/ui/field";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
} from "@/components/ui/card";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
export function ContextLibrary() {
  const query = useQueryClient();
  const [search, setSearch] = useState("");
  const [tab, setTab] = useState("knowledge");
  const upload = useRef<HTMLInputElement>(null);
  const [deleting, setDeleting] = useState<{
    kind: "memory" | "knowledge";
    row: ContextItem;
  } | null>(null);
  const { action, busy, error } = useCatalogAction();
  const memory = useQuery({
    queryKey: ["memory"],
    queryFn: ({ signal }) =>
      platformRequest<ContextItem[]>(
        "/context/memory",
        "GET",
        undefined,
        signal,
      ),
  });
  const knowledge = useQuery({
    queryKey: ["knowledge"],
    queryFn: ({ signal }) =>
      platformRequest<ContextItem[]>(
        "/context/knowledge",
        "GET",
        undefined,
        signal,
      ),
  });
  const settings = useQuery({
    queryKey: ["memory-settings"],
    queryFn: ({ signal }) =>
      platformRequest<{ enabled: boolean }>(
        "/memory-settings",
        "GET",
        undefined,
        signal,
      ),
  });
  return (
    <section className="platform-page">
      <div className="platform-page-inner flex flex-col gap-6">
        <PageHeader
          kind="knowledge"
          title="知识与记忆"
          description="管理参考资料与个人偏好。"
          actions={
            <>
              {tab === "knowledge" && (
                <>
                  <Button
                    variant="outline"
                    disabled={busy}
                    onClick={() => upload.current?.click()}
                  >
                    <Upload data-icon="inline-start" />
                    导入文件
                  </Button>
                  <Field className="hidden">
                    <FieldLabel htmlFor="knowledge-file">
                      导入文件（.txt / .md）
                    </FieldLabel>
                    <Input
                      ref={upload}
                      id="knowledge-file"
                      type="file"
                      accept=".txt,.md,.markdown"
                      disabled={busy}
                      tabIndex={-1}
                      onChange={(event) => {
                        const file = event.target.files?.[0];
                        if (!file) return;
                        const input = event.target;
                        void action(async () => {
                          if (file.size > 128000)
                            throw new Error("文本文件过大，请拆分后导入");
                          const content = await file.text();
                          if (content.length > 32000)
                            throw new Error(
                              "文本超过 32000 字符，请拆分后导入",
                            );
                          await platformRequest("/context/knowledge", "POST", {
                            title: file.name,
                            content,
                          });
                          input.value = "";
                        });
                      }}
                    />
                  </Field>
                </>
              )}
              <ContextEditor
                key={tab}
                kind={tab === "memory" ? "memory" : "knowledge"}
                onSaved={() => query.invalidateQueries({ queryKey: [tab] })}
              />
            </>
          }
        />
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {[memory, knowledge, settings].map((request, index) =>
          request.error ? (
            <Alert key={index} variant="destructive">
              <AlertDescription>{request.error.message}</AlertDescription>
              <Button variant="outline" onClick={() => void request.refetch()}>
                重新读取
              </Button>
            </Alert>
          ) : null,
        )}
        <Tabs value={tab} onValueChange={setTab}>
          <div className="agent-library-toolbar">
            <TabsList aria-label="资料类型">
              <TabsTrigger value="knowledge">
                <EntityIcon kind="knowledge" />
                知识库
              </TabsTrigger>
              <TabsTrigger value="memory">
                <EntityIcon kind="memory" />
                个人记忆
              </TabsTrigger>
            </TabsList>
            <div className="agent-library-search">
              <Search aria-hidden="true" />
              <Input
                aria-label={tab === "knowledge" ? "搜索资料" : "搜索记忆"}
                placeholder="搜索标题或内容…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>
          {(
            [
              ["memory", memory.data],
              ["knowledge", knowledge.data],
            ] as const
          ).map(([kind, rows]) => (
            <TabsContent
              key={kind}
              value={kind}
              className="flex flex-col gap-3"
            >
              <p className="text-sm text-muted-foreground">
                {kind === "memory"
                  ? "在直接对话中使用你的语言、写作风格等偏好。试运行和委派任务不会读取或保存个人记忆。"
                  : "保存产品介绍、业务规则等资料，再到智能体编辑页添加使用。"}
              </p>
              {kind === "memory" && (
                <label className="flex items-center justify-between gap-4 rounded-xl border p-4 text-sm">
                  <span>
                    在后续任务中使用个人记忆
                    <span className="mt-1 block text-xs text-muted-foreground">
                      关闭后停止读取和写入偏好，已有条目和聊天记录保留。
                    </span>
                  </span>
                  <Switch
                    aria-label="使用个人记忆"
                    checked={settings.data?.enabled ?? false}
                    disabled={busy || !settings.data}
                    onCheckedChange={(enabled) => {
                      void action(() =>
                        platformRequest("/memory-settings", "PUT", { enabled }),
                      );
                    }}
                  />
                </label>
              )}
              {(kind === "memory" ? memory : knowledge).isPending && (
                <LoadingNotice label="正在读取资料…" className="min-h-16" />
              )}
              {rows?.length === 0 && (
                <ResourceEmpty
                  kind={kind}
                  title={
                    kind === "memory" ? "还没有个人记忆" : "还没有参考资料"
                  }
                  description={
                    kind === "memory"
                      ? "保存回答语言、写作风格等偏好，供后续任务使用"
                      : "添加产品介绍或业务规则，也可以导入已有的文本文件"
                  }
                />
              )}
              {rows
                ?.filter((row) =>
                  `${row.title} ${row.content}`
                    .toLowerCase()
                    .includes(search.trim().toLowerCase()),
                )
                .map((row) => (
                  <Card key={row.id}>
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2">
                        <EntityIcon kind={kind} />
                        <span className="min-w-0 break-words">
                          {row.title || "个人记忆"}
                        </span>
                      </CardTitle>
                      <CardDescription>
                        {row.enabled ? "启用" : "已停用"}
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <details>
                        <summary className="cursor-pointer text-sm text-muted-foreground">
                          查看内容
                        </summary>
                        <p className="mt-3 max-h-72 overflow-auto whitespace-pre-wrap break-words text-sm">
                          {row.content}
                        </p>
                      </details>
                    </CardContent>
                    <CardFooter className="flex gap-2">
                      <ContextEditor
                        kind={kind}
                        row={row}
                        onSaved={() =>
                          query.invalidateQueries({ queryKey: [kind] })
                        }
                      />
                      {kind === "memory" && (
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={busy}
                          onClick={() =>
                            void action(() =>
                              platformRequest(
                                `/context/${kind}/${row.id}`,
                                "PUT",
                                { ...row, enabled: !row.enabled },
                              ),
                            )
                          }
                        >
                          {row.enabled ? "停用" : "启用"}
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        size="sm"
                        className="ml-auto text-destructive"
                        disabled={busy}
                        onClick={() => setDeleting({ kind, row })}
                      >
                        <Trash2 data-icon="inline-start" />
                        删除
                      </Button>
                    </CardFooter>
                  </Card>
                ))}
              {!!rows?.length &&
                !rows.some((row) =>
                  `${row.title} ${row.content}`
                    .toLowerCase()
                    .includes(search.trim().toLowerCase()),
                ) && (
                  <p
                    role="status"
                    className="py-6 text-sm text-muted-foreground"
                  >
                    没有匹配的资料，请换个关键词。
                  </p>
                )}
            </TabsContent>
          ))}
        </Tabs>
        <Dialog
          open={!!deleting}
          onOpenChange={(open) => {
            if (!open && !busy) setDeleting(null);
          }}
        >
          <DialogContent>
            <DialogHeader>
              <DialogTitle>
                删除{deleting?.kind === "memory" ? "记忆" : "资料"}
              </DialogTitle>
              <DialogDescription>
                将永久删除“{deleting?.row.title || "个人记忆"}
                ”，此操作无法撤销。
              </DialogDescription>
            </DialogHeader>
            {error && (
              <p role="alert" className="text-sm text-destructive">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => setDeleting(null)}
              >
                取消
              </Button>
              <Button
                variant="destructive"
                disabled={busy}
                onClick={async () => {
                  if (
                    deleting &&
                    (await action(() =>
                      platformRequest(
                        `/context/${deleting.kind}/${deleting.row.id}`,
                        "DELETE",
                      ),
                    ))
                  )
                    setDeleting(null);
                }}
              >
                {busy ? "删除中…" : "确认删除"}
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      </div>
    </section>
  );
}
