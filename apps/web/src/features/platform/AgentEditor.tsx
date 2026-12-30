import { requestNavigation, useUnsavedChanges } from "@/lib/unsavedChanges";
import { agentTools, sharingNotice } from "./agentTools";
import { SkillVersionPreview } from "@/features/skills/SkillVersionPreview";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useEffect, useState } from "react";
import { cn } from "cn";
import { X } from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import {
  SheetHeader,
  SheetTitle,
  SheetDescription,
  SheetFooter,
} from "@/components/ui/sheet";
import { ResourcePicker } from "./ResourcePicker";
import {
  useSkills,
  skillTitle,
  skillDescription,
} from "@/features/skills/catalog";
import { useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { PageBack } from "@/components/page-back";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field";
import { platformRequest } from "@/lib/platform";
import {
  useCatalogAction,
  type Agent,
  type AgentMcpChoice,
  type ContextItem,
} from "./catalog";
export function AgentEditor({
  agent,
  onClose,
  onSaved,
  initialTab = "basic",
  skillUsage,
  backLabel = "返回智能体库",
  presentation = "page",
  onBusyChange,
}: {
  agent: Agent;
  onClose: () => void;
  onSaved?: () => void;
  initialTab?: "basic" | "skills" | "mcp";
  skillUsage?: (revision: string) => string;
  backLabel?: string;
  presentation?: "page" | "sheet";
  onBusyChange?: (busy: boolean) => void;
}) {
  const skills = useSkills();
  const [baseline, setBaseline] = useState(agent);
  const savedDraft = baseline.draft;
  const [draft, setDraft] = useState(agent.draft);
  const [tab, setTab] = useState<string>(initialTab);
  const [preview, setPreview] = useState<{
    id: string;
    revision: string;
  } | null>(null);
  const [bindings, setBindings] = useState(agent.draft.skills ?? []);
  const [mcpBindings, setMcpBindings] = useState(agent.draft.mcps ?? []);
  const mcps = useQuery({
    queryKey: ["mcps", "agent", agent.id],
    queryFn: ({ signal }) =>
      platformRequest<AgentMcpChoice[]>(
        `/agents/${agent.id}/mcp`,
        "GET",
        undefined,
        signal,
      ),
  });
  const [knowledgeIds, setKnowledgeIds] = useState(
    agent.draft.knowledge_ids ?? [],
  );
  const dirty =
    JSON.stringify({ shareable: false, ...draft }) !==
      JSON.stringify({ shareable: false, ...savedDraft }) ||
    JSON.stringify(bindings) !== JSON.stringify(savedDraft.skills ?? []) ||
    JSON.stringify(mcpBindings) !== JSON.stringify(savedDraft.mcps ?? []) ||
    JSON.stringify(knowledgeIds) !==
      JSON.stringify(savedDraft.knowledge_ids ?? []);
  // Cached data may refresh after opening. Update an untouched form together
  // with its comparison baseline; keep both intact while the user is editing.
  if (
    (agent.draft !== savedDraft || agent.revision !== baseline.revision) &&
    !dirty
  ) {
    setBaseline(agent);
    setDraft(agent.draft);
    setBindings(agent.draft.skills ?? []);
    setMcpBindings(agent.draft.mcps ?? []);
    setKnowledgeIds(agent.draft.knowledge_ids ?? []);
  }
  useUnsavedChanges(dirty);
  const close = () => requestNavigation(onClose);
  const { action, busy, error } = useCatalogAction();
  useEffect(() => {
    onBusyChange?.(busy);
  }, [busy, onBusyChange]);
  const embedded = presentation === "sheet";
  const Header = embedded ? SheetHeader : "div";
  const Title = embedded ? SheetTitle : "h2";
  const Description = embedded ? SheetDescription : "p";
  const Footer = embedded ? SheetFooter : "div";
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
    <section
      className={cn(
        "flex flex-col",
        embedded ? "min-h-0 flex-1" : "mx-auto max-w-3xl gap-5",
      )}
    >
      {!embedded && (
        <PageBack onClick={close} disabled={busy}>
          {backLabel}
        </PageBack>
      )}
      <Header className={cn(embedded && "shrink-0 border-b px-6 py-5")}>
        <div className="flex items-start justify-between gap-3">
          <Title className="text-xl font-medium">
            {readOnly ? "查看" : "编辑"} {agent.name} · {agent.id.slice(0, 8)}
          </Title>
          {embedded && (
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="关闭编辑"
              disabled={busy}
              onClick={close}
            >
              <X />
            </Button>
          )}
        </div>
        <Description className="mt-2 text-sm text-muted-foreground">
          {readOnly
            ? "此智能体已删除，仅供查看。"
            : "修改草稿不会改变已发布版本。保存后可试运行，再发布新版本。"}
          {agent.published_version && (
            <span className="mt-2 block">
              发布版本 {agent.published_version.slice(0, 8)}
            </span>
          )}
        </Description>
      </Header>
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
        className={cn(embedded && "flex min-h-0 flex-1 flex-col")}
        onSubmit={(event) => {
          event.preventDefault();
          const data = new FormData(event.currentTarget);
          if (!readOnly && knowledge.data)
            void action(async () => {
              await platformRequest(`/agents/${agent.id}`, "PUT", {
                ...draft,
                expected_revision: baseline.revision,
                name: String(data.get("name")),
                description: String(data.get("description")),
                instructions: String(data.get("instructions")),
                tools: agentTools
                  .filter(({ id }) => data.get(id) === "on")
                  .map(({ id }) => id),
                skills: bindings,
                mcps: mcpBindings.map(({ id }) => ({ id })),
                knowledge_ids: knowledgeIds,
              });
              onSaved?.();
              onClose();
            });
        }}
      >
        <div className={cn(embedded && "min-h-0 flex-1 overflow-y-auto p-6")}>
          <Tabs value={tab} onValueChange={setTab} className="mb-5">
            <TabsList className="agent-editor-tabs">
              <TabsTrigger value="basic">
                <EntityIcon kind="agent" />
                基本信息
              </TabsTrigger>
              <TabsTrigger value="rules">
                <EntityIcon kind="prompt" />
                提示词
              </TabsTrigger>
              <TabsTrigger value="tools">
                <EntityIcon kind="tool" />
                工具
              </TabsTrigger>
              <TabsTrigger value="mcp">
                <EntityIcon kind="mcp" />
                MCP
              </TabsTrigger>
              <TabsTrigger value="knowledge">
                <EntityIcon kind="knowledge" />
                知识库
              </TabsTrigger>
              <TabsTrigger value="skills">
                <EntityIcon kind="skill" />
                技能
              </TabsTrigger>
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
                    onChange={(e) =>
                      setDraft({ ...draft, name: e.target.value })
                    }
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
                <Field orientation="horizontal">
                  <Checkbox
                    id="agent-shareable"
                    className="mt-1"
                    checked={draft.shareable ?? false}
                    onCheckedChange={(checked) =>
                      setDraft({ ...draft, shareable: checked === true })
                    }
                    disabled={busy || readOnly}
                    aria-describedby="agent-sharing-notice"
                  />
                  <div className="flex flex-col gap-1">
                    <FieldLabel htmlFor="agent-shareable">
                      允许其他助手复用本助手的任务
                    </FieldLabel>
                    <p
                      id="agent-sharing-notice"
                      className="text-sm text-muted-foreground"
                    >
                      {sharingNotice}
                    </p>
                  </div>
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
                  新建时默认不启用工具。只勾选这个智能体需要的工具。
                </p>
                {agentTools.map((tool) => (
                  <Field key={tool.id} orientation="horizontal">
                    <Checkbox
                      className="mt-1"
                      id={`capability-${tool.id}`}
                      name={tool.id}
                      checked={draft.tools?.includes(tool.id) ?? false}
                      onCheckedChange={(checked) =>
                        setDraft({
                          ...draft,
                          tools:
                            checked === true
                              ? [...(draft.tools ?? []), tool.id]
                              : draft.tools?.filter((id) => id !== tool.id),
                        })
                      }
                      disabled={busy || readOnly}
                    />
                    <div className="flex flex-col gap-1">
                      <FieldLabel htmlFor={`capability-${tool.id}`}>
                        <EntityIcon kind="tool" />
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
                {knowledge.error && (
                  <p role="alert">
                    {knowledge.error.message}
                    <Button
                      type="button"
                      onClick={() => void knowledge.refetch()}
                    >
                      重新加载资料
                    </Button>
                  </p>
                )}
                <ResourcePicker
                  title="资料"
                  pending={knowledge.isPending}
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
            <div hidden={tab !== "mcp"}>
              <FieldGroup>
                <p className="text-sm text-muted-foreground">
                  选择此智能体使用的 MCP
                  连接。发布后，其他使用者需单独授权自己的连接。
                </p>
                <p className="text-sm text-muted-foreground">
                  仅可添加已检测出可用工具的连接。请在侧栏「MCP」中测试连接。连接配置或工具目录变化后，需重新试运行并发布。
                </p>
                {mcps.error && (
                  <p role="alert">
                    {mcps.error.message}
                    <Button type="button" onClick={() => void mcps.refetch()}>
                      重新加载 MCP
                    </Button>
                  </p>
                )}
                <ResourcePicker
                  title="MCP"
                  pending={mcps.isPending}
                  items={(mcps.data ?? []).map((item) => ({
                    id: item.id,
                    name: item.name,
                    disabled: !item.tools.length,
                    description:
                      item.tools.map((tool) => tool.name).join(" · ") ||
                      "尚未检测工具",
                  }))}
                  selected={mcpBindings.map((binding) => binding.id)}
                  disabled={busy || readOnly || !mcps.data}
                  onAdd={(id) => setMcpBindings([...mcpBindings, { id }])}
                  onRemove={(id) =>
                    setMcpBindings(
                      mcpBindings.filter((binding) => binding.id !== id),
                    )
                  }
                  extra={(id) => {
                    const item = mcps.data?.find(
                      (connection) => connection.id === id,
                    );
                    return (
                      <p className="mt-1 text-xs text-muted-foreground">
                        {item
                          ? item.tools.length
                            ? `${item.tools.length} 个工具 · ${item.tools.map((tool) => tool.name).join("、")}`
                            : "尚未检测工具，可在 MCP 页面测试连接。"
                          : "连接已不可用，请移除或重新选择。"}
                      </p>
                    );
                  }}
                />
              </FieldGroup>
            </div>
            <div hidden={tab !== "skills"}>
              <FieldGroup>
                <p className="text-sm text-muted-foreground">
                  技能（Skills）是可复用的任务操作说明，可包含脚本和参考文件。仅限手动触发的技能无法在工作流委派中使用。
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
                  pending={skills.isPending}
                  items={(skills.data ?? []).map((s) => ({
                    ...s,
                    name: skillTitle(s),
                    searchName: s.name,
                    description: skillUsage
                      ? skillUsage(s.revision) + " · " + skillDescription(s)
                      : skillDescription(s),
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
                        {skillUsage && bound && (
                          <p className="text-xs text-muted-foreground">
                            {skillUsage(bound.revision)}
                          </p>
                        )}
                        {skill?.enabled &&
                        bound?.revision !== skill.revision ? (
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
          </FieldGroup>
        </div>
        {error && (
          <div className={cn(embedded && "px-6 pb-4")}>
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          </div>
        )}
        <Footer
          className={cn(
            "flex items-center justify-end gap-3 border-t bg-background",
            embedded
              ? "shrink-0 flex-row justify-end px-6 py-4"
              : "sticky bottom-0 py-4",
          )}
        >
          <Button
            type="button"
            variant="outline"
            onClick={close}
            disabled={busy}
          >
            {readOnly ? "关闭" : "取消"}
          </Button>
          {!readOnly && (
            <Button
              type="submit"
              disabled={busy || !knowledge.data || !skills.data}
            >
              {busy ? "正在保存…" : "保存草稿"}
            </Button>
          )}
        </Footer>
      </form>
      {preview && (
        <SkillVersionPreview {...preview} onClose={() => setPreview(null)} />
      )}
    </section>
  );
}
