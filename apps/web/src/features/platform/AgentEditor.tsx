import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { agentTools } from "./agentTools";
import { DeleteAgentDialog } from "./DeleteAgentDialog";
import { SkillVersionPreview } from "@/features/skills/SkillVersionPreview";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useState } from "react";
import { ResourcePicker } from "./ResourcePicker";
import { useSkills } from "@/features/skills/catalog";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { platformRequest } from "@/lib/platform";
import { useCatalogAction, type Agent, type ContextItem } from "./catalog";
export function AgentEditor({
  agent,
  onClose,
  onSaved,
  backLabel = "返回智能体库",
}: {
  agent: Agent;
  onClose: () => void;
  onSaved?: () => void;
  backLabel?: string;
}) {
  const skills = useSkills();
  const [draft, setDraft] = useState(agent.draft);
  const [deleting, setDeleting] = useState(false);
  const [tab, setTab] = useState("basic");
  const [preview, setPreview] = useState<{
    id: string;
    revision: string;
  } | null>(null);
  const [bindings, setBindings] = useState(agent.draft.skills ?? []);
  const [knowledgeIds, setKnowledgeIds] = useState(
    agent.draft.knowledge_ids ?? [],
  );
  const dirty =
    JSON.stringify(draft) !== JSON.stringify(agent.draft) ||
    JSON.stringify(bindings) !== JSON.stringify(agent.draft.skills ?? []) ||
    JSON.stringify(knowledgeIds) !==
      JSON.stringify(agent.draft.knowledge_ids ?? []);
  useUnsavedChanges(dirty);
  const close = () => requestNavigation(onClose);
  const { action, busy, error } = useCatalogAction();
  const readOnly = !!agent.archived;
  const knowledge = useQuery({
    queryKey: ["knowledge", agent.id],
    queryFn: ({ signal }) =>
      platformRequest<ContextItem[]>(
        `/agents/${agent.id}/knowledge`,
        "GET",
        undefined,
        signal,
      ),
  });
  return (
    <section className="mx-auto flex max-w-3xl flex-col gap-5">
      <Button
        variant="ghost"
        className="self-start"
        onClick={close}
        disabled={busy}
      >
        {backLabel}
      </Button>
      <div>
        <h2 className="text-xl font-medium">
          {readOnly ? "查看" : "编辑"} {agent.name} · {agent.id.slice(0, 8)}
        </h2>
        <p className="mt-2 text-sm text-muted-foreground">
          {readOnly
            ? "此智能体已删除，仅供查看。"
            : "修改草稿不会改变已发布版本。保存后可试运行，再发布新版本。"}
        </p>
      </div>
      {agent.draft_error && !readOnly && (
        <Alert variant="destructive">
          <AlertDescription>{agent.draft_error}</AlertDescription>
        </Alert>
      )}
      {knowledge.error && (
        <p role="alert">
          {knowledge.error.message}{" "}
          <Button variant="outline" onClick={() => void knowledge.refetch()}>
            重新加载资料
          </Button>
        </p>
      )}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          if (!readOnly && knowledge.data)
            void action(async () => {
              await platformRequest(`/agents/${agent.id}`, "PUT", {
                ...agent.draft,
                name: String(data.get("name")),
                description: String(data.get("description")),
                instructions: String(data.get("instructions")),
                tools: ["collaboration", "execution", "web"].filter(
                  (name) => data.get(name) === "on",
                ),
                skills: bindings,
                knowledge_ids: knowledgeIds,
              });
              onSaved?.();
              onClose();
            });
        }}
      >
        <Tabs value={tab} onValueChange={setTab} className="mb-5">
          <TabsList>
            <TabsTrigger value="basic">基本信息</TabsTrigger>
            <TabsTrigger value="rules">提示词</TabsTrigger>
            <TabsTrigger value="tools">工具</TabsTrigger>
            <TabsTrigger value="knowledge">知识库</TabsTrigger>
            <TabsTrigger value="skills">技能</TabsTrigger>
          </TabsList>
        </Tabs>
        <FieldGroup>
          <div hidden={tab !== "basic"}>
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="agent-name">名称</FieldLabel>
                <Input
                  id="agent-name"
                  name="name"
                  onInvalid={() => setTab("basic")}
                  required
                  value={draft.name}
                  disabled={busy || readOnly}
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="agent-description">简介</FieldLabel>
                <Input
                  id="agent-description"
                  name="description"
                  placeholder="例如：整理销售报表，分析销售趋势"
                  value={draft.description}
                  disabled={busy || readOnly}
                  onChange={(e) =>
                    setDraft({ ...draft, description: e.target.value })
                  }
                />
              </Field>
            </FieldGroup>
          </div>
          <div hidden={tab !== "rules"}>
            <FieldGroup>
              <Field>
                <FieldLabel htmlFor="agent-instructions">提示词</FieldLabel>
                <p className="text-sm text-muted-foreground">
                  告诉智能体扮演什么角色、怎样完成任务，以及如何回答用户。
                </p>
                <Textarea
                  className="h-80 field-sizing-fixed overflow-y-auto"
                  id="agent-instructions"
                  name="instructions"
                  onInvalid={() => setTab("rules")}
                  required
                  value={draft.instructions}
                  disabled={busy || readOnly}
                  onChange={(e) =>
                    setDraft({ ...draft, instructions: e.target.value })
                  }
                />
              </Field>
            </FieldGroup>
          </div>
          <div hidden={tab !== "tools"}>
            <FieldGroup>
              <p className="text-sm text-muted-foreground">
                勾选允许使用的工具，智能体会根据任务需要调用。
              </p>
              {agentTools.map((tool) => (
                <Field key={tool.id} orientation="horizontal">
                  <input
                    type="checkbox"
                    className="mt-1 size-4 accent-primary"
                    id={`capability-${tool.id}`}
                    name={tool.id}
                    checked={draft.tools?.includes(tool.id) ?? false}
                    onChange={(e) =>
                      setDraft({
                        ...draft,
                        tools: e.target.checked
                          ? [...(draft.tools ?? []), tool.id]
                          : draft.tools?.filter((id) => id !== tool.id),
                      })
                    }
                    disabled={busy || readOnly}
                  />
                  <div className="flex flex-col gap-1">
                    <FieldLabel htmlFor={`capability-${tool.id}`}>
                      {tool.name}
                    </FieldLabel>
                    <p className="text-sm text-muted-foreground">
                      {tool.description}
                    </p>
                  </div>
                </Field>
              ))}
            </FieldGroup>
          </div>
          <div hidden={tab !== "knowledge"}>
            <FieldGroup>
              <p className="text-sm text-muted-foreground">
                添加产品介绍、业务规则等参考资料，供智能体回答问题时使用。资料在「知识与记忆」中管理。
              </p>
              <ResourcePicker
                title="资料"
                items={(knowledge.data ?? []).map((k) => ({
                  id: k.id,
                  name: k.title || "未命名资料",
                  description: k.content,
                }))}
                extra={(id) => (
                  <details className="mt-2 text-sm">
                    <summary className="cursor-pointer text-muted-foreground">
                      查看内容
                    </summary>
                    <p className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap">
                      {knowledge.data?.find((item) => item.id === id)
                        ?.content ?? "资料暂不可用"}
                    </p>
                  </details>
                )}
                selected={knowledgeIds}
                disabled={busy || readOnly || !knowledge.data}
                onAdd={(id) => setKnowledgeIds([...knowledgeIds, id])}
                onRemove={(id) =>
                  setKnowledgeIds(knowledgeIds.filter((k) => k !== id))
                }
              />
            </FieldGroup>
          </div>
          <div hidden={tab !== "skills"}>
            <FieldGroup>
              <p className="text-sm text-muted-foreground">
                技能（Skills）是可复用的任务操作说明，可包含脚本和参考文件。选择后，智能体就能按这些说明完成任务。
              </p>
              {skills.error && (
                <p role="alert">
                  {skills.error.message}
                  <Button type="button" onClick={() => void skills.refetch()}>
                    重新加载技能
                  </Button>
                </p>
              )}
              <ResourcePicker
                title="技能"
                items={(skills.data ?? []).map((s) => ({
                  ...s,
                  disabled: !s.enabled,
                }))}
                selected={bindings.map((b) => b.id)}
                disabled={busy || readOnly || !skills.data}
                onAdd={(id) => {
                  const skill = skills.data?.find((s) => s.id === id);
                  if (skill)
                    setBindings([
                      ...bindings,
                      { id, revision: skill.revision },
                    ]);
                }}
                onRemove={(id) =>
                  setBindings(bindings.filter((b) => b.id !== id))
                }
                extra={(id) => {
                  const skill = skills.data?.find((s) => s.id === id);
                  const bound = bindings.find((b) => b.id === id);
                  return (
                    <>
                      <Button
                        type="button"
                        variant="link"
                        onClick={() => bound && setPreview(bound)}
                      >
                        查看内容 · {bound?.revision.slice(0, 8)}
                      </Button>
                      {skill?.enabled && bound?.revision !== skill.revision ? (
                        <Button
                          type="button"
                          variant="link"
                          disabled={busy || readOnly}
                          onClick={() =>
                            setBindings(
                              bindings.map((b) =>
                                b.id === id
                                  ? { ...b, revision: skill.revision }
                                  : b,
                              ),
                            )
                          }
                        >
                          更新到最新版
                        </Button>
                      ) : null}
                    </>
                  );
                }}
              />
            </FieldGroup>
          </div>
          {dirty && (
            <p role="status" className="text-sm text-muted-foreground">
              有未保存的修改
            </p>
          )}
          <div className="sticky bottom-0 flex items-center gap-3 border-t bg-background py-4">
            <Button
              type="button"
              variant="outline"
              onClick={close}
              disabled={busy}
            >
              {backLabel}
            </Button>
            {!agent.archived && (
              <Button
                type="button"
                variant="destructive"
                disabled={busy || readOnly}
                onClick={() => setDeleting(true)}
              >
                删除智能体
              </Button>
            )}
            {error && <p role="alert">{error}</p>}
            {!readOnly && (
              <Button
                type="submit"
                disabled={busy || !knowledge.data || !skills.data}
              >
                {busy ? "正在保存…" : "保存草稿"}
              </Button>
            )}
          </div>
        </FieldGroup>
      </form>
      {deleting && (
        <DeleteAgentDialog
          agent={agent}
          onClose={() => setDeleting(false)}
          onDeleted={onClose}
        />
      )}
      {preview && (
        <SkillVersionPreview {...preview} onClose={() => setPreview(null)} />
      )}
    </section>
  );
}
