import { skillTitle } from "@/features/skills/catalog";
import { useState, useRef, type RefObject } from "react";
import {
  ArrowRightFromLine,
  ArrowRightToLine,
  ClipboardCheck,
  Braces,
  Plug,
  Calculator,
  ChevronRight,
  GitBranch,
  GitMerge,
  PanelLeftClose,
  Plus,
  Search,
  StickyNote,
  TextCursorInput,
  Star,
  Workflow,
  X,
} from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Operation, Port } from "./types";
import type { PublishedAgent } from "../catalog";
import { useResources } from "./ToolAccess";
import { useLibraryPreferences } from "./LibraryPreferences";
import {
  picker,
  agentPreset,
  toolPreset,
  flowPreset,
  presetToken,
  presetOp,
  type Preset,
} from "./resourcePicker";
import { commonSteps, descriptions, titles } from "./nodes";

const families: [string, Operation[]][] = [
  ["常用步骤", commonSteps],
  ["工作流", ["subflow"]],
  ["工具", ["mcp", "extract"]],
  ["数据处理", ["text", "math"]],
  ["流程控制", ["merge"]],
  ["标注", ["note"]],
];

export const componentMime = "application/x-orchmesh-component";

export function ComponentIcon({ operation }: { operation: Operation }) {
  if (operation === "agent") return <EntityIcon kind="agent" />;
  const icons = {
    input: ArrowRightFromLine,
    human: ClipboardCheck,
    output: ArrowRightToLine,
    condition: GitBranch,
    merge: GitMerge,
    math: Calculator,
    text: TextCursorInput,
    mcp: Plug,
    extract: Braces,
    note: StickyNote,
    subflow: Workflow,
  };
  return (
    <EntityIcon
      kind={
        operation === "condition" || operation === "merge"
          ? "delegation"
          : operation === "note"
            ? "skill"
            : "step"
      }
      icon={icons[operation]}
    />
  );
}

export function CanvasLibrary({
  search,
  agents = [],
  add,
  hide,
  locked,
  options,
  reset,
}: {
  search: RefObject<HTMLInputElement | null>;
  agents?: PublishedAgent[];
  add: (operation: Operation, key?: string, preset?: Preset) => void;
  options?: Map<string, Port[]>;
  reset: () => void;
  hide: () => void;
  locked: boolean;
}) {
  const [advanced, toggleAdvanced] = useState(false);
  const [filter, change] = useState("");
  const [folded, fold] = useState<string[]>([]);
  const query = filter.trim().toLowerCase();
  const { resources, options: tools, onConnect, error } = useResources();
  const expandedLibrary = advanced || !!query || !!options;
  const prefs = useLibraryPreferences();
  const [tab, switchTab] = useState<"all" | "favorites" | "recent">("all");
  const listRef = useRef<HTMLElement>(null);
  const found = picker(agents, tools, resources, query, options);
  const skills = found.skills.filter((s) => !options || s.agents.length);
  const hasAssets = !!(
    found.agents.length ||
    found.flows.length ||
    found.servers.size ||
    skills.length ||
    found.assistants.length
  );
  const agentDescriptions = new Map(
    agents.map((a) => [a.published_version, a.description]),
  );
  const connect = () =>
    onConnect?.(undefined, (t) => add("mcp", undefined, toolPreset(t)));
  function row(
    op: Operation,
    port?: Port,
    preset?: Preset,
    label?: string,
    sub?: string,
  ) {
    const token = preset ? presetToken(preset) : op;
    const tag = port ? token + "|" + port.key : token;
    const name = preset?.name ?? titles[op];
    const resource = preset?.tool
      ? preset.tool.connection + " / " + name
      : name;
    const kind = preset?.binding
      ? "助手 "
      : preset?.tool
        ? "工具 "
        : preset?.subflow
          ? "子流程 "
          : "";
    const title = preset?.binding
      ? agentDescriptions.get(preset.binding.version_id)
      : preset?.tool
        ? resources?.tools?.[preset.tool.key]?.description
        : preset?.subflow
          ? name
          : descriptions[op];
    const action =
      (label ?? "添加" + kind + resource) +
      (port?.key === "add"
        ? "并自动添加字段"
        : port
          ? "并连接" + port.label
          : "");
    const favorite = prefs?.favorites.includes(token);
    const hint = port
      ? port.key === "add"
        ? "自动添加字段"
        : "连接 " + port.label
      : sub;
    return (
      <div className="omf-library-row" key={tag}>
        <button
          type="button"
          className="omf-tool"
          aria-label={action}
          title={title && title !== name ? action + "\n" + title : action}
          disabled={locked}
          draggable={!locked}
          onClick={() => add(op, port?.key, preset)}
          onDragStart={(e) => {
            e.dataTransfer.effectAllowed = "copy";
            e.dataTransfer.setData(componentMime, tag);
          }}
        >
          <ComponentIcon operation={op} />
          <span className="min-w-0 flex-1 text-left">
            <span className="block truncate">{name}</span>
            {hint && (
              <small className="block truncate text-muted-foreground">
                {hint}
              </small>
            )}
          </span>
        </button>
        {prefs && (
          <button
            type="button"
            className="omf-favorite"
            aria-label={
              "收藏 " +
              (label ?? kind + resource) +
              (port ? " · " + port.label : "")
            }
            title={favorite ? "取消收藏" : "收藏组件"}
            aria-pressed={favorite}
            onClick={() => prefs.toggle(token)}
          >
            <Star size={14} fill={favorite ? "currentColor" : "none"} />
          </button>
        )}
      </div>
    );
  }
  function item(preset: Preset, label?: string, sub?: string) {
    const render = (port?: Port) =>
      row(presetOp(preset), port, preset, label, sub);
    if (!options) return [render()];
    const ports = options.get(presetToken(preset)) ?? [];
    // A resource can have several compatible parameters. Prefer a field
    // the user searched for, including when adding via the Enter key.
    const exact = ports.find((p) => p.key.toLowerCase() === query);
    if (exact) return [render(exact)];
    const matching = ports.filter((p) =>
      [p.key, p.label].join(" ").toLowerCase().includes(query),
    );
    return (matching.length ? matching : ports).map(render);
  }
  const matches = families
    .map(([name, list]) => ({
      name,
      list: list
        .flatMap((op) =>
          (options ? (options.get(op) ?? []) : [undefined]).map((port) => ({
            op,
            port,
          })),
        )
        .filter(({ op, port }) =>
          [name, op, titles[op], descriptions[op], port?.label]
            .join(" ")
            .toLowerCase()
            .includes(query),
        ),
    }))
    .filter((group) => group.list.length);
  function savedRows(tokens: string[]) {
    const current = new Map<string, Preset>();
    for (const preset of [
      ...found.agents.map(agentPreset),
      ...found.assistants.map(agentPreset),
      ...skills.flatMap((s) => s.agents.map(agentPreset)),
      ...Array.from(found.servers.values()).flat().map(toolPreset),
      ...found.flows.map(flowPreset),
    ])
      current.set(presetToken(preset), preset);
    // Preserve the user's order and hide resources no longer visible in
    // this account, query or connection context.
    return tokens.flatMap((token) => {
      const preset = current.get(token);
      if (preset) return item(preset, undefined, preset.tool?.connection);
      return matches.flatMap((group) =>
        group.list
          .filter(({ op }) => op === token)
          .map(({ op, port }) => row(op, port)),
      );
    });
  }
  const pinned = tab === "all" ? undefined : savedRows(prefs?.[tab] ?? []);
  return (
    <aside className="omf-library" aria-label="组件库">
      <div className="omf-search">
        <Search size={16} />
        <Input
          type="search"
          aria-label="搜索组件"
          ref={search}
          placeholder="组件、工具或技能"
          value={filter}
          onChange={(ev) => change(ev.target.value)}
          onKeyDown={(ev) => {
            if (ev.key === "Escape") {
              ev.stopPropagation();
              if (filter) change("");
              else hide();
            }
            if (ev.key === "Enter" && !ev.nativeEvent.isComposing && !locked) {
              const rows =
                listRef.current?.querySelectorAll<HTMLButtonElement>(
                  ".omf-tool",
                ) ?? [];
              Array.from(rows)
                .find((item) => !item.closest("details:not([open])"))
                ?.click();
            }
          }}
        />
        {filter ? (
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label="清空搜索"
            onClick={() => {
              change("");
              search.current?.focus();
            }}
          >
            <X />
          </Button>
        ) : (
          <kbd>/</kbd>
        )}
      </div>
      <div className="omf-library-head">
        <strong>{options ? "可连接的组件" : "组件"}</strong>
        {options && (
          <Button size="xs" variant="ghost" onClick={reset}>
            取消连线
          </Button>
        )}
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="收起组件库"
          title="收起组件库"
          onClick={hide}
        >
          <PanelLeftClose />
        </Button>
      </div>
      {prefs && (
        <div className="omf-library-tabs" role="group" aria-label="组件范围">
          {(
            [
              ["all", "全部"],
              ["favorites", "收藏"],
              ["recent", "最近"],
            ] as const
          ).map(([scope, label]) => (
            <button
              key={scope}
              aria-pressed={scope === tab}
              onClick={() => switchTab(scope)}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      <section
        ref={listRef}
        className="omf-components"
        aria-label="可添加的组件"
      >
        {error && (
          <p className="text-xs text-destructive" role="alert">
            {error}
          </p>
        )}
        {pinned ? (
          pinned.length ? (
            pinned
          ) : (
            <p className="omf-help">
              {query || options
                ? "没有匹配的组件"
                : tab === "recent"
                  ? "最近添加的组件会显示在这里"
                  : "点击星标收藏常用组件"}
            </p>
          )
        ) : (
          <>
            {matches
              .find((g) => g.name === "常用步骤")
              ?.list.map(({ op, port }) => row(op, port))}
            {!query && !options && (
              <button
                type="button"
                className="omf-category"
                aria-expanded={advanced}
                onClick={() => toggleAdvanced(!advanced)}
              >
                <ChevronRight size={14} />
                高级组件
              </button>
            )}
            {expandedLibrary && !!found.flows.length && (
              <details
                className="omf-family"
                open={!!query || found.flows.length <= 3}
              >
                <summary>
                  已发布工作流 <small>{found.flows.length}</small>
                </summary>
                {found.flows.map((flow) => item(flowPreset(flow)))}
              </details>
            )}
            {!!found.agents.length && (
              <details
                className="omf-family"
                open={!!query || found.agents.length <= 3}
              >
                <summary>
                  已发布助手 <small>{found.agents.length}</small>
                </summary>
                {found.agents.map((a) => item(agentPreset(a)))}
              </details>
            )}
            {expandedLibrary &&
              (!!found.servers.size ||
                !!found.assistants.length ||
                (!query && onConnect && !options)) && (
                <div className="omf-resources">
                  <div className="omf-category">
                    <Plug size={14} />
                    MCP{" "}
                    {onConnect && !options && (
                      <button
                        className="ml-auto flex items-center gap-1 text-primary"
                        disabled={locked}
                        onClick={connect}
                      >
                        <Plus size={12} />
                        {tools.length ? "管理连接" : "添加连接"}
                      </button>
                    )}
                  </div>
                  {Array.from(found.servers, ([name, items]) => (
                    <details
                      key={name}
                      className="omf-family omf-server"
                      open={
                        !!query ||
                        (found.servers.size === 1 && items.length <= 4)
                      }
                    >
                      <summary>
                        <span className="truncate">{name}</span>
                        <small>{items.length}</small>
                      </summary>
                      {items.map((tool) => item(toolPreset(tool)))}
                    </details>
                  ))}
                  {!!found.assistants.length && (
                    <details className="omf-family" open={!!query}>
                      <summary>
                        由助手按需调用 <small>{found.assistants.length}</small>
                      </summary>
                      {found.assistants.map((a) =>
                        item(
                          agentPreset(a),
                          "由 " + a.name + " 按需调用 MCP",
                          Object.keys(
                            resources?.agents.find(
                              (v) => v.version_id === a.published_version,
                            )?.connections ?? {},
                          ).join("、"),
                        ),
                      )}
                    </details>
                  )}
                  {!tools.length && !query && !options && onConnect && (
                    <button
                      disabled={locked}
                      className="omf-help text-left"
                      onClick={connect}
                    >
                      添加或检测个人连接后，工具会显示在这里。
                    </button>
                  )}
                </div>
              )}
            {!!skills.length && (
              <details className="omf-family" open={!!query}>
                <summary>
                  技能 Skills <small>{skills.length}</small>
                </summary>
                {skills.map(({ skill, agents: available }) => (
                  <div key={skill.id} className="omf-skill">
                    <div
                      title={skill.description}
                      className="flex items-center gap-2"
                    >
                      <EntityIcon kind="skill" />
                      <span className="truncate">{skillTitle(skill)}</span>
                    </div>
                    {available.length ? (
                      available.map((a) =>
                        item(
                          agentPreset(a),
                          "使用 " + skillTitle(skill) + " · " + a.name,
                        ),
                      )
                    ) : (
                      <span className="omf-help">
                        {skill.mode === "manual"
                          ? "仅限手动触发"
                          : skill.mode === "unavailable"
                            ? "不可用"
                            : "未找到已绑定的自有助手"}
                      </span>
                    )}
                  </div>
                ))}
              </details>
            )}
            {hasAssets && <hr className="my-1" />}
            {!matches.length && !hasAssets && (
              <p className="p-3 text-sm text-muted-foreground">
                没有匹配的组件
              </p>
            )}
            {expandedLibrary &&
              matches
                .filter((g) => g.name !== "常用步骤")
                .map(({ name, list }) => {
                  const expanded = !!query || !folded.includes(name);
                  return (
                    <div key={name}>
                      <button
                        className="omf-category"
                        aria-expanded={expanded}
                        disabled={!!query}
                        onClick={() =>
                          fold(
                            expanded
                              ? [...folded, name]
                              : folded.filter((k) => k !== name),
                          )
                        }
                      >
                        <ChevronRight size={14} />
                        {name}
                      </button>
                      {expanded && list.map(({ op, port }) => row(op, port))}
                    </div>
                  );
                })}
          </>
        )}
      </section>
      <p>{locked ? "已锁定，解锁后可添加组件" : "拖到画布，或点击添加"}</p>
    </aside>
  );
}
