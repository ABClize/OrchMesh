import { useId, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { platformRequest } from "@/lib/platform";
import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
} from "@/components/ui/card";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { MessageCircle, Upload } from "lucide-react";
import { LoadingNotice } from "@/components/loading-notice";
import { decode } from "./catalog";
import {
  type Draft,
  type Submitted,
  type Submission,
  type Trial,
  statusLabels,
  openSkillTrial,
  openSkillCreator,
} from "./authoring";

const root = "/skill-authoring";
export function ZipSkillUpload({
  label,
  busy,
  onUpload,
}: {
  label: string;
  busy: boolean;
  onUpload: (file: File) => Promise<void>;
}) {
  const picker = useRef<HTMLInputElement>(null);
  return (
    <>
      <Button
        variant="outline"
        disabled={busy}
        onClick={() => picker.current?.click()}
      >
        <Upload data-icon="inline-start" />
        {label}
      </Button>
      <Input
        ref={picker}
        type="file"
        accept=".zip"
        aria-label={label}
        hidden
        disabled={busy}
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) void onUpload(file);
          e.target.value = "";
        }}
      />
    </>
  );
}
function zipForm(file: File) {
  if (!file.name.toLowerCase().endsWith(".zip"))
    throw new Error("请上传 ZIP 格式的完整技能包。");
  const form = new FormData();
  form.append("file", file);
  return form;
}
async function trySkill(item: Draft) {
  const result = await platformRequest<{ conversation_id: string }>(
    `${root}/drafts/${item.id}/trial`,
    "POST",
    { version: item.version, request_id: crypto.randomUUID() },
  );
  openSkillTrial(result.conversation_id);
}
async function submitSkill(item: Draft) {
  return platformRequest(`${root}/drafts/${item.id}/submit`, "POST", {
    version: item.version,
    request_id: crypto.randomUUID(),
  });
}
function canSubmit(item: Draft) {
  return !item.pending_id && item.status !== "approved";
}

export function MySkills({ initialId }: { initialId?: string | null }) {
  const query = useQueryClient();
  const [selected, setSelected] = useState(initialId ?? null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const list = useQuery({
    queryKey: ["skill-drafts"],
    queryFn: ({ signal }) =>
      platformRequest<Draft[]>(`${root}/drafts`, "GET", undefined, signal),
  });
  const detail = useQuery({
    queryKey: ["skill-draft", selected],
    enabled: !!selected,
    queryFn: ({ signal }) =>
      platformRequest<Draft>(
        `${root}/drafts/${selected}`,
        "GET",
        undefined,
        signal,
      ),
  });
  async function action(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await work();
      await Promise.all([
        query.invalidateQueries({ queryKey: ["skill-drafts"] }),
        query.invalidateQueries({ queryKey: ["skill-draft"] }),
        query.invalidateQueries({ queryKey: ["capabilities"] }),
      ]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="h-full overflow-y-auto p-6">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-xl font-medium">我的技能</h1>
            <p className="mt-2 text-sm text-muted-foreground">
              让 OrchMesh 创建，或上传 ZIP
              技能包。提交审核，通过后发布到技能库。
            </p>
          </div>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() =>
              void action(async () => {
                await list.refetch({ throwOnError: true });
                if (selected) await detail.refetch({ throwOnError: true });
              })
            }
          >
            刷新
          </Button>
        </header>
        {(error || list.error || detail.error) && (
          <Alert variant="destructive">
            <AlertDescription>
              {error || list.error?.message || detail.error?.message}
            </AlertDescription>
          </Alert>
        )}
        {selected ? (
          <>
            <Button
              variant="ghost"
              className="self-start"
              onClick={() => requestNavigation(() => setSelected(null))}
            >
              返回我的技能
            </Button>
            {detail.isPending ? (
              <LoadingNotice label="正在读取技能…" />
            ) : (
              detail.data && (
                <DraftEditor
                  key={detail.data.id}
                  item={detail.data}
                  busy={busy}
                  action={action}
                />
              )
            )}
          </>
        ) : (
          <>
            <div className="flex flex-wrap gap-3">
              <Button disabled={busy} onClick={openSkillCreator}>
                <MessageCircle data-icon="inline-start" />让 OrchMesh 创建
              </Button>
              <ZipSkillUpload
                label="上传 ZIP"
                busy={busy}
                onUpload={(file) =>
                  action(async () => {
                    const item = await platformRequest<Draft>(
                      `${root}/upload`,
                      "POST",
                      zipForm(file),
                    );
                    setSelected(item.id);
                  })
                }
              />
            </div>
            {list.isPending ? (
              <LoadingNotice label="正在读取我的技能…" />
            ) : !list.error && !list.data?.length ? (
              <p className="text-sm text-muted-foreground">
                还没有技能。对话中生成的技能会自动保存在这里。
              </p>
            ) : (
              <div className="grid gap-4 sm:grid-cols-2">
                {list.data?.map((item) => (
                  <Card key={item.id}>
                    <CardHeader>
                      <CardTitle className="flex flex-wrap items-center gap-2">
                        <span className="min-w-0 break-words">{item.name}</span>
                        <Badge variant="outline">
                          {statusLabels[item.status] ?? item.status}
                        </Badge>
                      </CardTitle>
                      <CardDescription className="line-clamp-3">
                        {item.description}
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="mt-auto flex flex-wrap gap-2">
                      {canSubmit(item) && (
                        <Button
                          disabled={busy}
                          onClick={() => void action(() => submitSkill(item))}
                        >
                          提交审核
                        </Button>
                      )}
                      <Button
                        variant="outline"
                        disabled={busy}
                        onClick={() => void action(() => trySkill(item))}
                      >
                        试用
                      </Button>
                      <Button
                        variant="ghost"
                        disabled={busy}
                        onClick={() => setSelected(item.id)}
                      >
                        查看
                      </Button>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}

function DraftEditor({
  item,
  busy,
  action,
}: {
  item: Draft;
  busy: boolean;
  action: (work: () => Promise<unknown>) => Promise<void>;
}) {
  function initial(source: Draft, path = "SKILL.md") {
    const chosen = path in source.files ? path : "SKILL.md";
    const original = decode(source.files[chosen]) ?? "";
    return {
      path: chosen,
      content: original,
      original,
      version: source.version,
      observedVersion: source.version,
    };
  }
  const [editor, setEditor] = useState(() => initial(item));
  const [newPath, setNewPath] = useState("");
  const [viewing, setViewing] = useState<string | null>(null);
  const dirty =
    editor.content !== editor.original || !(editor.path in item.files);
  if (item.version !== editor.observedVersion) {
    setEditor(
      dirty
        ? { ...editor, observedVersion: item.version }
        : initial(item, editor.path),
    );
  }
  const conflict = dirty && editor.version !== item.version;
  useUnsavedChanges(dirty);
  function select(path: string, source = item) {
    const text = decode(source.files[path] ?? "") ?? "";
    setEditor({
      path,
      content: text,
      original: text,
      version: source.version,
      observedVersion: source.version,
    });
  }
  const binary =
    editor.path in item.files && decode(item.files[editor.path]) === null;
  const disabled = busy || dirty || conflict;
  const latest = item.submissions[0];
  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2">
            {item.name}
            <Badge variant="outline">{statusLabels[item.status]}</Badge>
          </CardTitle>
          <CardDescription>{item.description}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {latest?.status === "rejected" && latest.reason && (
            <Alert>
              <AlertDescription>
                退回说明（第 {latest.version} 版）：{latest.reason}
              </AlertDescription>
            </Alert>
          )}
          {item.pending_id && (
            <p className="text-sm text-muted-foreground">
              {latest?.version !== item.version
                ? `正在审核第 ${latest.version} 版，后续修改已保存为新草稿。`
                : "已提交审核，通过后会发布到技能库。"}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {canSubmit(item) && (
              <Button
                disabled={disabled}
                onClick={() => void action(() => submitSkill(item))}
              >
                提交审核
              </Button>
            )}
            <Button
              variant="outline"
              disabled={disabled}
              onClick={() => void action(() => trySkill(item))}
            >
              试用
            </Button>
            <ZipSkillUpload
              label="更新 ZIP"
              busy={disabled}
              onUpload={(file) =>
                action(async () => {
                  const saved = await platformRequest<Draft>(
                    `${root}/upload?id=${item.id}&version=${item.version}`,
                    "POST",
                    zipForm(file),
                  );
                  select("SKILL.md", saved);
                })
              }
            />
            {item.pending_id && (
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() =>
                  void action(() =>
                    platformRequest(
                      `${root}/submissions/${item.pending_id}/withdraw`,
                      "POST",
                    ),
                  )
                }
              >
                撤回审核
              </Button>
            )}
          </div>
          {dirty && (
            <p className="text-sm text-muted-foreground">
              先保存文件修改，再试用或提交审核。
            </p>
          )}
          <details open={dirty || undefined}>
            <summary className="cursor-pointer text-sm">
              查看与编辑文件（{Object.keys(item.files).length}）
            </summary>
            <div className="mt-4 flex flex-col gap-4">
              {conflict && (
                <Alert>
                  <AlertDescription>
                    草稿已在别处更新，当前文字已保留。请复制需要的内容，再加载新版。
                  </AlertDescription>
                  <Button variant="outline" onClick={() => select("SKILL.md")}>
                    放弃修改，加载新版
                  </Button>
                </Alert>
              )}
              <FieldGroup>
                <Field>
                  <FieldLabel htmlFor="draft-file">草稿文件</FieldLabel>
                  <NativeSelect
                    id="draft-file"
                    value={editor.path}
                    disabled={busy || dirty}
                    onChange={(e) => select(e.target.value)}
                  >
                    {Object.keys(item.files).map((path) => (
                      <NativeSelectOption key={path}>{path}</NativeSelectOption>
                    ))}
                    {!(editor.path in item.files) && (
                      <NativeSelectOption>{editor.path}</NativeSelectOption>
                    )}
                  </NativeSelect>
                </Field>
                <Field>
                  <FieldLabel htmlFor="draft-content">文件内容</FieldLabel>
                  {binary ? (
                    <p>二进制资源可下载，修改请重新上传完整技能包。</p>
                  ) : (
                    <Textarea
                      id="draft-content"
                      className="min-h-80 font-mono text-xs"
                      value={editor.content}
                      disabled={busy}
                      onChange={(e) =>
                        setEditor({ ...editor, content: e.target.value })
                      }
                    />
                  )}
                </Field>
              </FieldGroup>
              <div className="flex flex-wrap gap-2">
                <Button
                  disabled={busy || !dirty || conflict || binary}
                  onClick={() =>
                    void action(async () => {
                      const saved = await platformRequest<Draft>(
                        `${root}/drafts/${item.id}/file`,
                        "PUT",
                        {
                          path: editor.path,
                          content: editor.content,
                          version: editor.version,
                        },
                      );
                      select(editor.path, saved);
                    })
                  }
                >
                  保存修改
                </Button>
                {dirty && (
                  <Button
                    variant="ghost"
                    disabled={busy}
                    onClick={() => select("SKILL.md")}
                  >
                    取消修改
                  </Button>
                )}
                <Button
                  variant="outline"
                  disabled={disabled || editor.path === "SKILL.md"}
                  onClick={() =>
                    void action(async () => {
                      const saved = await platformRequest<Draft>(
                        `${root}/drafts/${item.id}/file?path=${encodeURIComponent(editor.path)}&version=${item.version}`,
                        "DELETE",
                      );
                      select("SKILL.md", saved);
                    })
                  }
                >
                  删除当前资源
                </Button>
                <Button
                  variant="outline"
                  disabled={busy || !(editor.path in item.files)}
                  onClick={() => download(item.files, editor.path)}
                >
                  下载当前文件
                </Button>
              </div>
              <FieldGroup>
                <Field>
                  <FieldLabel htmlFor="new-resource">添加文本资源</FieldLabel>
                  <div className="flex gap-2">
                    <Input
                      id="new-resource"
                      placeholder="例如 references/example.md"
                      value={newPath}
                      onChange={(e) => setNewPath(e.target.value)}
                      disabled={disabled}
                    />
                    <Button
                      variant="outline"
                      disabled={disabled || !newPath || newPath in item.files}
                      onClick={() => {
                        select(newPath);
                        setNewPath("");
                      }}
                    >
                      添加文件
                    </Button>
                  </div>
                </Field>
              </FieldGroup>
            </div>
          </details>
        </CardContent>
      </Card>
      <TrialHistory trials={item.trials} />
      {!!item.submissions.length && (
        <details>
          <summary className="cursor-pointer text-sm">
            审核记录（{item.submissions.length}）
          </summary>
          <div className="mt-3 flex flex-col gap-4">
            {item.submissions.map((s) => (
              <Card key={s.id}>
                <CardHeader>
                  <CardTitle>
                    第 {s.version} 版 · {statusLabels[s.status]}
                  </CardTitle>
                  {s.reason && <CardDescription>{s.reason}</CardDescription>}
                </CardHeader>
                <CardContent>
                  <Button
                    variant="outline"
                    onClick={() => setViewing(viewing === s.id ? null : s.id)}
                  >
                    查看提交文件
                  </Button>
                  {viewing === s.id && (
                    <div className="mt-3">
                      <SubmissionPreview id={s.id} />
                    </div>
                  )}
                </CardContent>
              </Card>
            ))}
          </div>
        </details>
      )}
    </>
  );
}

function download(files: Record<string, string>, path: string) {
  const bytes = Uint8Array.from(atob(files[path]), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(
    new Blob([bytes], { type: "application/octet-stream" }),
  );
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = path.split("/").at(-1) ?? "resource";
  anchor.click();
  URL.revokeObjectURL(url);
}
function TrialHistory({
  trials,
  readOnly = false,
}: {
  trials: Trial[];
  readOnly?: boolean;
}) {
  return (
    <details>
      <summary className="cursor-pointer text-sm">
        试用记录（{trials.length}）
      </summary>
      <div className="mt-3 flex flex-col gap-2">
        {trials.map((t) => (
          <details key={t.task_id}>
            <summary className="cursor-pointer text-sm">
              v{t.version} · {t.status}
            </summary>
            <div className="mt-2 flex flex-col gap-2">
              <p className="whitespace-pre-wrap text-sm">
                试用输入：{t.prompt}
              </p>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs">
                {t.output || "暂无已完成的文字结果"}
              </pre>
              {!readOnly && (
                <Button
                  className="self-start"
                  variant="link"
                  onClick={() => openSkillTrial(t.conversation_id)}
                >
                  打开试用对话
                </Button>
              )}
            </div>
          </details>
        ))}
        {!trials.length && (
          <p className="text-sm text-muted-foreground">尚无试用任务。</p>
        )}
      </div>
    </details>
  );
}
function FilePreview({
  files,
  baseFiles = {},
}: {
  files: Record<string, string>;
  baseFiles?: Record<string, string>;
}) {
  const selectId = useId();
  const [path, setPath] = useState("SKILL.md");
  const paths = [
    ...new Set([...Object.keys(files), ...Object.keys(baseFiles)]),
  ].sort();
  const previous = baseFiles[path];
  const current = files[path];
  return (
    <div className="flex flex-col gap-3">
      <Field>
        <FieldLabel htmlFor={selectId}>提交文件（只读）</FieldLabel>
        <NativeSelect
          id={selectId}
          value={path}
          onChange={(e) => setPath(e.target.value)}
        >
          {paths.map((p) => (
            <NativeSelectOption key={p} value={p}>
              {p}
              {previousLabel(
                baseFiles[p],
                files[p],
                Object.keys(baseFiles).length > 0,
              )}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </Field>
      <div className="grid gap-3 md:grid-cols-2">
        {Object.keys(baseFiles).length > 0 && (
          <div>
            <p className="mb-2 text-sm">提交时的公开版本</p>
            <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs">
              {previous === undefined
                ? "此版本无该文件"
                : (decode(previous) ?? "二进制资源")}
            </pre>
          </div>
        )}
        <div>
          <p className="mb-2 text-sm">本次提交</p>
          <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded-md bg-muted p-3 text-xs">
            {current === undefined
              ? "已删除该文件"
              : (decode(current) ?? "二进制资源")}
          </pre>
        </div>
      </div>
      {current !== undefined && (
        <Button
          className="self-start"
          variant="outline"
          onClick={() => download(files, path)}
        >
          下载提交文件
        </Button>
      )}
    </div>
  );
}
function previousLabel(
  before: string | undefined,
  after: string | undefined,
  compare: boolean,
) {
  return !compare
    ? ""
    : before === undefined
      ? " · 新增"
      : after === undefined
        ? " · 删除"
        : before === after
          ? " · 未改动"
          : " · 已修改";
}
function SubmissionPreview({ id }: { id: string }) {
  const detail = useQuery({
    queryKey: ["skill-submission", id],
    queryFn: ({ signal }) =>
      platformRequest<Submitted>(
        `${root}/submissions/${id}`,
        "GET",
        undefined,
        signal,
      ),
  });
  return detail.isPending ? (
    <LoadingNotice label="读取冻结文件…" />
  ) : detail.error ? (
    <Alert variant="destructive">
      <AlertDescription>{detail.error.message}</AlertDescription>
      <Button variant="outline" onClick={() => void detail.refetch()}>
        重新读取
      </Button>
    </Alert>
  ) : (
    detail.data && (
      <FilePreview
        files={detail.data.files}
        baseFiles={detail.data.base_files}
      />
    )
  );
}
export function SkillReviews() {
  const query = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const list = useQuery({
    queryKey: ["skill-submissions"],
    queryFn: ({ signal }) =>
      platformRequest<Submitted[]>(
        `${root}/submissions`,
        "GET",
        undefined,
        signal,
      ),
  });
  const detail = useQuery({
    queryKey: ["skill-submission", selected],
    enabled: !!selected,
    queryFn: ({ signal }) =>
      platformRequest<Submitted>(
        `${root}/submissions/${selected}`,
        "GET",
        undefined,
        signal,
      ),
  });
  useUnsavedChanges(!!reason);
  async function review(decision: string) {
    setBusy(true);
    setError("");
    try {
      await platformRequest<Submission>(
        `${root}/submissions/${selected}/review`,
        "POST",
        { decision, reason },
      );
      setReason("");
      setSelected(null);
      await Promise.all([
        query.invalidateQueries({ queryKey: ["skill-submissions"] }),
        query.invalidateQueries({ queryKey: ["skill-drafts"] }),
        query.invalidateQueries({ queryKey: ["skill-draft"] }),
        query.invalidateQueries({ queryKey: ["skill-submission"] }),
        query.invalidateQueries({ queryKey: ["skills"] }),
        query.invalidateQueries({ queryKey: ["capabilities"] }),
      ]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="h-full overflow-y-auto p-6">
      <div className="mx-auto flex max-w-5xl flex-col gap-5">
        <header className="flex items-center justify-between gap-3">
          <h1 className="text-xl font-medium">待审核技能</h1>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => {
              void list.refetch();
              if (selected) void detail.refetch();
            }}
          >
            刷新
          </Button>
        </header>
        {(error || list.error || detail.error) && (
          <Alert variant="destructive">
            <AlertDescription>
              {error || list.error?.message || detail.error?.message}
            </AlertDescription>
          </Alert>
        )}
        {selected ? (
          <>
            <Button
              variant="ghost"
              className="self-start"
              onClick={() =>
                requestNavigation(() => {
                  setSelected(null);
                  setReason("");
                })
              }
            >
              返回待审核
            </Button>
            {detail.isPending ? (
              <LoadingNotice label="读取提交快照…" />
            ) : (
              detail.data && (
                <Card>
                  <CardHeader>
                    <CardTitle>
                      {detail.data.name} · v{detail.data.version}
                    </CardTitle>
                    <CardDescription>
                      申请人：{detail.data.author} ·{" "}
                      {statusLabels[detail.data.status]}
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-4">
                    <p className="text-sm text-muted-foreground">
                      审核针对以下冻结文件包。查看文件不会运行脚本。
                    </p>
                    <FilePreview
                      key={detail.data.id}
                      files={detail.data.files}
                      baseFiles={detail.data.base_files}
                    />
                    <TrialHistory trials={detail.data.trials} readOnly />
                    {detail.data.status === "pending" ? (
                      <>
                        <Field>
                          <FieldLabel htmlFor="review-reason">
                            审核说明（退回必填）
                          </FieldLabel>
                          <Textarea
                            id="review-reason"
                            value={reason}
                            disabled={busy}
                            onChange={(e) => setReason(e.target.value)}
                            maxLength={8000}
                          />
                        </Field>
                        <div className="flex gap-3">
                          <Button
                            disabled={busy}
                            onClick={() => void review("approve")}
                          >
                            通过并发布 v{detail.data.version}
                          </Button>
                          <Button
                            variant="outline"
                            disabled={busy || !reason.trim()}
                            onClick={() => void review("reject")}
                          >
                            退回修改
                          </Button>
                        </div>
                      </>
                    ) : (
                      <p>
                        处理结果：{statusLabels[detail.data.status]}{" "}
                        {detail.data.reason}
                      </p>
                    )}
                  </CardContent>
                </Card>
              )
            )}
          </>
        ) : list.isPending ? (
          <LoadingNotice label="读取审核队列…" />
        ) : !list.error && !list.data?.length ? (
          <p>暂无待审核技能。</p>
        ) : (
          list.data?.map((s) => (
            <Card key={s.id}>
              <CardHeader>
                <CardTitle>
                  {s.name} · v{s.version}
                </CardTitle>
                <CardDescription>
                  {s.author} · {s.description}
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Button
                  variant="outline"
                  onClick={() => {
                    setSelected(s.id);
                    setReason("");
                    setError("");
                  }}
                >
                  查看申请
                </Button>
              </CardContent>
            </Card>
          ))
        )}
      </div>
    </section>
  );
}
