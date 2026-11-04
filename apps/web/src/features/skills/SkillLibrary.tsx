import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { MySkills, SkillReviews } from "./SkillAuthoring";
import { AdminAgentEditor } from "@/features/admin/AdminAgentEditor";
import { LoadingNotice } from "@/components/loading-notice";
import { useState } from "react";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/features/auth/useAuth";
import { platformRequest } from "@/lib/platform";
import { Button } from "@/components/ui/button";
import { PageBack } from "@/components/page-back";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardAction,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { RefreshCw, Trash2 } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { SkillPage } from "./SkillPage";
import { decode, useSkills, type Detail, type Skill } from "./catalog";
import { DeleteSkillDialog } from "./DeleteSkillDialog";
export { useSkills } from "./catalog";
export function SkillLibrary({
  initialDraftId,
}: {
  initialDraftId?: string | null;
}) {
  const { me } = useAuth();
  const query = useQueryClient();
  const [tab, setTab] = useState(initialDraftId ? "mine" : "published");
  const [viewPublic, setViewPublic] = useState<string | null>(null);
  const view =
    tab === "mine"
      ? {
          title: "我的技能",
          description: "管理本人创建的技能，以及从公共技能库添加的技能。",
          keys: ["skill-drafts", "skill-draft", "skill-installations"],
        }
      : tab === "review"
        ? {
            title: "待审核技能",
            description: undefined,
            keys: ["skill-submissions", "skill-submission"],
          }
        : {
            title: "技能库",
            description: "浏览公共技能，添加到我的技能后可在对话中使用。",
            keys: ["skills", "skill"],
          };
  const filters = {
    predicate: (item: { queryKey: readonly unknown[] }) =>
      view.keys.includes(String(item.queryKey[0])),
  };
  const fetching = useIsFetching(filters) > 0;
  const navigation = (
    <TabsList aria-label="技能库分类">
      <TabsTrigger value="published">公共技能</TabsTrigger>
      <TabsTrigger value="mine">我的技能</TabsTrigger>
      {me.data?.is_superuser && (
        <TabsTrigger value="review">待审核</TabsTrigger>
      )}
    </TabsList>
  );
  return (
    <Tabs
      value={tab}
      onValueChange={(value) =>
        requestNavigation(() => {
          setViewPublic(null);
          setTab(value);
        })
      }
      className="h-full min-h-0 flex-col"
    >
      <SkillPage
        title={view.title}
        description={view.description}
        navigation={navigation}
        tab={
          tab === "mine" ? "mine" : tab === "review" ? "review" : "published"
        }
        actions={
          <Button
            variant="outline"
            disabled={fetching}
            onClick={() =>
              void query.refetchQueries({ ...filters, type: "active" })
            }
          >
            <RefreshCw data-icon="inline-start" />
            刷新
          </Button>
        }
      >
        {tab === "mine" ? (
          <MySkills
            embedded
            initialId={initialDraftId}
            onViewPublic={(id) => {
              setViewPublic(id);
              setTab("published");
            }}
          />
        ) : tab === "review" && me.data?.is_superuser ? (
          <SkillReviews embedded />
        ) : (
          <PublishedSkills
            key={viewPublic ?? "catalog"}
            initialId={viewPublic}
            onBack={
              viewPublic
                ? () => {
                    setViewPublic(null);
                    setTab("mine");
                  }
                : undefined
            }
          />
        )}
      </SkillPage>
    </Tabs>
  );
}
function PublishedSkills({
  initialId,
  onBack,
}: {
  initialId?: string | null;
  onBack?: () => void;
}) {
  const { me } = useAuth();
  const admin = !!me.data?.is_superuser;
  const query = useQueryClient();
  const list = useSkills();
  const [editing, setEditing] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(initialId ?? null);
  const [deleting, setDeleting] = useState<{
    skill: Skill;
    returnFocus: HTMLElement;
  } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [success, setSuccess] = useState("");
  const detail = useQuery({
    queryKey: ["skill", selected],
    enabled: !!selected,
    queryFn: ({ signal }) =>
      platformRequest<Detail>(`/skills/${selected}`, "GET", undefined, signal),
  });
  const failedRead =
    selected && detail.error ? detail : list.error ? list : null;
  async function action(work: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError("");
    setSuccess("");
    try {
      await work();
      await query.invalidateQueries({ queryKey: ["skills"] });
      await query.invalidateQueries({ queryKey: ["skill"] });
      await query.invalidateQueries({ queryKey: ["capabilities"] });
      await query.invalidateQueries({ queryKey: ["skill-installations"] });
      setSuccess(message);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  if (editing)
    return (
      <AdminAgentEditor
        id={editing}
        onClose={() => {
          setEditing(null);
          void detail.refetch();
        }}
        backLabel="返回技能详情"
      />
    );
  return (
    <>
      {selected && (
        <PageBack
          disabled={busy}
          onClick={() =>
            requestNavigation(() => {
              if (onBack) onBack();
              else setSelected(null);
              setError("");
              setSuccess("");
            })
          }
        >
          {onBack ? "返回我的技能" : "返回技能库"}
        </PageBack>
      )}
      {admin && deleting && (
        <DeleteSkillDialog
          key={deleting.skill.id}
          target={{ kind: "published", skill: deleting.skill }}
          returnFocus={deleting.returnFocus}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null);
            if (selected === deleting.skill.id) setSelected(null);
            setError("");
            setSuccess("技能已删除。");
          }}
        />
      )}
      {(error || list.error || detail.error) && (
        <Alert variant="destructive">
          <AlertDescription>
            {error || list.error?.message || detail.error?.message}
          </AlertDescription>
          {failedRead && (
            <Button
              variant="outline"
              disabled={failedRead.isFetching}
              onClick={() => void failedRead.refetch()}
            >
              重新读取
            </Button>
          )}
        </Alert>
      )}
      {success && (
        <p role="status" className="text-sm text-muted-foreground">
          {success}
        </p>
      )}
      {selected ? (
        <>
          {detail.isPending ? (
            <LoadingNotice label="正在读取技能…" className="min-h-16" />
          ) : (
            detail.data && (
              <SkillDetail
                key={detail.data.id}
                item={detail.data}
                admin={admin}
                busy={busy}
                action={action}
                onEditAgent={(id) => requestNavigation(() => setEditing(id))}
                onDelete={(returnFocus) =>
                  setDeleting({ skill: detail.data!, returnFocus })
                }
              />
            )
          )}
        </>
      ) : (
        <>
          {admin && (
            <details
              open={(list.isSuccess && list.data.length === 0) || undefined}
            >
              <summary className="cursor-pointer text-sm font-medium">
                导入技能
              </summary>
              <Card className="mt-3">
                <CardHeader>
                  <CardTitle>添加技能</CardTitle>
                  <CardDescription>
                    从代码仓库导入，或上传已有的技能文件。上传完整 ZIP
                    技能包，最大 10 MiB。
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const f = new FormData(e.currentTarget);
                      void action(
                        () =>
                          platformRequest("/skills/import", "POST", {
                            source: f.get("source"),
                            name: f.get("name"),
                          }),
                        "技能已导入，可到智能体编辑页添加。",
                      );
                    }}
                  >
                    <FieldGroup>
                      <div className="grid grid-cols-[2fr_1fr_auto] items-end gap-3">
                        <Field>
                          <FieldLabel htmlFor="skill-source">
                            仓库地址
                          </FieldLabel>
                          <Input
                            id="skill-source"
                            name="source"
                            placeholder="owner/repository"
                            required
                            disabled={busy}
                          />
                        </Field>
                        <Field>
                          <FieldLabel htmlFor="skill-name">
                            仓库中的技能名称
                          </FieldLabel>
                          <Input
                            id="skill-name"
                            name="name"
                            placeholder="例如：web-design-guidelines"
                            required
                            disabled={busy}
                          />
                        </Field>
                        <Button disabled={busy}>
                          {busy ? "正在处理…" : "在线导入"}
                        </Button>
                      </div>
                      <Field>
                        <FieldLabel htmlFor="skill-upload">
                          上传技能包
                        </FieldLabel>
                        <Input
                          id="skill-upload"
                          type="file"
                          accept=".zip"
                          disabled={busy}
                          onChange={(e) => {
                            const file = e.target.files?.[0];
                            if (file) {
                              const f = new FormData();
                              f.append("file", file);
                              void action(
                                () =>
                                  platformRequest("/skills/upload", "POST", f),
                                "技能已上传，可到智能体编辑页添加。",
                              );
                            }
                            e.target.value = "";
                          }}
                        />
                      </Field>
                    </FieldGroup>
                  </form>
                </CardContent>
              </Card>
            </details>
          )}
          {list.isPending ? (
            <LoadingNotice label="正在加载技能库…" className="min-h-16" />
          ) : list.isError && !list.data?.length ? null : !list.data?.length ? (
            <Card>
              <CardContent className="flex flex-col items-center gap-3 py-12">
                <EntityIcon kind="skill" />
                <p>还没有技能</p>
                <p className="text-sm text-muted-foreground">
                  {admin
                    ? "先导入一份操作指南，再到智能体编辑页添加。"
                    : "请联系管理员添加技能。"}
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              {list.data.map((s) => (
                <Card key={s.id}>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2">
                      <EntityIcon kind="skill" />
                      <span className="min-w-0 break-words">
                        {s.name} {!s.enabled && "· 已停用"}
                      </span>
                    </CardTitle>
                    <CardDescription>{s.description}</CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-wrap items-center justify-between gap-3">
                    <span className="truncate text-xs text-muted-foreground">
                      {s.source === "upload"
                        ? "本地上传"
                        : s.source === "reviewed"
                          ? "审核发布"
                          : s.source}
                    </span>
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="outline"
                        disabled={busy || s.installed || !s.enabled}
                        onClick={() =>
                          void action(
                            () =>
                              platformRequest(
                                `/skill-installations/${s.id}`,
                                "PUT",
                              ),
                            `已将 ${s.name} 添加到我的技能。`,
                          )
                        }
                      >
                        {s.installed ? "已添加" : "添加到我的技能"}
                      </Button>
                      <Button
                        variant="outline"
                        disabled={busy}
                        onClick={() => {
                          setSuccess("");
                          setSelected(s.id);
                        }}
                      >
                        {admin ? "编辑" : "查看"}
                      </Button>
                      {admin && (
                        <Button
                          variant="destructive"
                          disabled={busy}
                          onClick={(event) =>
                            setDeleting({
                              skill: s,
                              returnFocus: event.currentTarget,
                            })
                          }
                        >
                          <Trash2 data-icon="inline-start" />
                          删除
                        </Button>
                      )}
                    </div>
                  </CardContent>
                </Card>
              ))}
            </div>
          )}
        </>
      )}
    </>
  );
}
function SkillDetail({
  item,
  onEditAgent,
  admin,
  busy,
  action,
  onDelete,
}: {
  item: Detail;
  onEditAgent: (id: string) => void;
  admin: boolean;
  busy: boolean;
  action: (work: () => Promise<unknown>, message: string) => Promise<void>;
  onDelete: (returnFocus: HTMLElement) => void;
}) {
  const initial = (source: Detail, selected = "SKILL.md") => {
    const path = selected in source.files ? selected : "SKILL.md";
    const original = decode(source.files[path] ?? "");
    return {
      path,
      original,
      content: original ?? "",
      revision: source.revision,
      observedRevision: source.revision,
    };
  };
  const [editor, setEditor] = useState(() => initial(item));
  const { path, original: text, content } = editor;
  const dirty = content !== (text ?? "");
  if (item.revision !== editor.observedRevision) {
    setEditor(
      dirty
        ? { ...editor, observedRevision: item.revision }
        : initial(item, path),
    );
  }
  const conflict = dirty && editor.revision !== item.revision;
  useUnsavedChanges(dirty);
  return (
    <Card>
      <CardHeader>
        {admin && (
          <CardAction>
            <Button
              variant="destructive"
              disabled={busy || dirty}
              onClick={(event) => onDelete(event.currentTarget)}
            >
              <Trash2 data-icon="inline-start" />
              删除技能
            </Button>
          </CardAction>
        )}
        <CardTitle className="min-w-0 break-words">{item.name}</CardTitle>
        <CardDescription>{item.description}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <p className="text-sm">
          {item.enabled
            ? "已启用 · 可以添加到智能体"
            : "已停用 · 不能添加到智能体"}
        </p>
        <p className="text-sm">
          使用此技能的智能体草稿：{!item.used_by.length && "还没有"}
          {item.used_by.map((agent) => (
            <Button
              key={agent.id}
              variant="link"
              disabled={busy}
              onClick={() => onEditAgent(agent.id)}
            >
              {agent.name} · {agent.id.slice(0, 8)}
            </Button>
          ))}
        </p>
        {!admin && (
          <div className="whitespace-pre-wrap text-sm leading-relaxed">
            {item.definition.content}
          </div>
        )}
        <details open={admin || undefined}>
          <summary className="cursor-pointer text-sm">
            {admin ? "编辑内容" : "查看文件"}
          </summary>
          <div className="mt-4 flex flex-col gap-4">
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="skill-file">选择文件</FieldLabel>
                <NativeSelect
                  id="skill-file"
                  value={path}
                  disabled={busy || dirty}
                  onChange={(e) => {
                    setEditor(initial(item, e.target.value));
                  }}
                >
                  {Object.keys(item.files).map((p) => (
                    <NativeSelectOption key={p}>{p}</NativeSelectOption>
                  ))}
                </NativeSelect>
              </Field>
              <Field>
                <FieldLabel htmlFor="skill-content">文件内容</FieldLabel>
                {text === null ? (
                  <p>
                    这个文件不能在线编辑。需要修改时，请上传包含它的完整技能包。
                  </p>
                ) : (
                  <Textarea
                    id="skill-content"
                    className="min-h-80 font-mono text-xs"
                    value={content}
                    readOnly={!admin}
                    disabled={busy}
                    onChange={(e) =>
                      setEditor({ ...editor, content: e.target.value })
                    }
                  />
                )}
              </Field>
            </FieldGroup>
            {admin && (
              <>
                {conflict && (
                  <p role="alert" className="text-sm text-destructive">
                    此技能已在别处更新，当前编辑内容已保留。请先复制需要保留的内容，再加载新版继续编辑。
                  </p>
                )}
                <div className="flex gap-3">
                  <Button
                    disabled={
                      busy || conflict || text === null || text === content
                    }
                    onClick={() =>
                      void action(async () => {
                        const saved = await platformRequest<Skill>(
                          `/skills/${item.id}/file`,
                          "PUT",
                          {
                            path,
                            content,
                            revision: editor.revision,
                          },
                        );
                        setEditor((previous) => ({
                          ...previous,
                          original: content,
                          revision: saved.revision,
                        }));
                      }, "修改已保存。")
                    }
                  >
                    保存修改
                  </Button>
                  {dirty && (
                    <Button
                      variant="ghost"
                      disabled={busy}
                      onClick={() => setEditor(initial(item, path))}
                    >
                      {conflict ? "放弃修改，加载新版" : "取消修改"}
                    </Button>
                  )}
                  {item.source !== "upload" && item.source !== "reviewed" && (
                    <Button
                      variant="outline"
                      disabled={busy || dirty}
                      onClick={() =>
                        void action(
                          () =>
                            platformRequest("/skills/import", "POST", {
                              source: item.source,
                              name: item.name,
                              replace_id: item.id,
                              revision: item.revision,
                            }),
                          "已从原仓库更新技能。",
                        )
                      }
                    >
                      从原仓库更新
                    </Button>
                  )}
                </div>
                {dirty && (
                  <p role="status" className="text-sm text-muted-foreground">
                    有未保存的修改。请先保存或取消修改，再切换文件、更新或删除技能。
                  </p>
                )}
                <details>
                  <summary className="cursor-pointer text-sm text-muted-foreground">
                    上传文件替换
                  </summary>
                  <Field className="mt-3">
                    <FieldLabel htmlFor="replace-skill">
                      上传新版技能包
                    </FieldLabel>
                    <Input
                      id="replace-skill"
                      type="file"
                      accept=".zip"
                      disabled={busy || dirty}
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) {
                          const f = new FormData();
                          f.append("file", file);
                          void action(
                            () =>
                              platformRequest(
                                `/skills/upload?replace_id=${item.id}&revision=${item.revision}`,
                                "POST",
                                f,
                              ),
                            "技能文件已替换。",
                          );
                        }
                        e.target.value = "";
                      }}
                    />
                  </Field>
                </details>
              </>
            )}
          </div>
        </details>
        {admin && (
          <details className="border-t pt-4">
            <summary className="cursor-pointer text-sm">启用与停用</summary>
            <div className="mt-3 flex flex-col gap-3">
              <p className="text-sm text-muted-foreground">
                停用后，不能再给智能体添加此技能。已有草稿需移除它后才能保存或试运行；已发布的智能体和已开始的任务不受影响。可以随时重新启用。
              </p>
              <div>
                <Button
                  variant="outline"
                  disabled={busy || dirty}
                  onClick={() =>
                    void action(
                      () =>
                        platformRequest(`/skills/${item.id}/state`, "PUT", {
                          enabled: !item.enabled,
                          revision: item.revision,
                        }),
                      item.enabled ? "技能已停用。" : "技能已启用。",
                    )
                  }
                >
                  {item.enabled ? "停用技能" : "重新启用"}
                </Button>
              </div>
            </div>
          </details>
        )}
      </CardContent>
    </Card>
  );
}
