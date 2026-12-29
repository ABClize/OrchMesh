import { useState, type RefObject } from "react";
import {
  ArrowRightFromLine,
  ArrowRightToLine,
  Boxes,
  Braces,
  Plug,
  Calculator,
  ChevronRight,
  FileText,
  GitBranch,
  GitMerge,
  PanelLeftClose,
  Plus,
  Search,
  StickyNote,
  TextCursorInput,
  X,
} from "lucide-react";
import { EntityIcon } from "@/components/entity-icon";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Operation, Port } from "./types";
import type { PublishedAgent } from "../catalog";
import { useResources } from "./ToolAccess";
import { picker, agentPreset, toolPreset, type Preset } from "./resourcePicker";
import { descriptions, titles } from "./nodes";

const families: [string, Operation[]][] = [
  ["输入与输出", ["input", "output"]],
  ["智能体", ["agent", "stock", "packaging"]],
  ["工具", ["mcp", "extract"]],
  ["数据处理", ["text", "math", "pack", "full"]],
  ["流程控制", ["condition", "merge"]],
  ["标注", ["note"]],
];

export const componentMime = "application/x-orchmesh-component";

export function ComponentIcon({ operation }: { operation: Operation }) {
  if (
    operation === "agent" ||
    operation === "stock" ||
    operation === "packaging"
  )
    return <EntityIcon kind="agent" />;
  const icons = {
    input: ArrowRightFromLine,
    output: ArrowRightToLine,
    condition: GitBranch,
    merge: GitMerge,
    math: Calculator,
    text: TextCursorInput,
    full: FileText,
    pack: Boxes,
    mcp: Plug,
    extract: Braces,
    note: StickyNote,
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
  options?: Map<Operation, Port[]>;
  reset: () => void;
  hide: () => void;
  locked: boolean;
}) {
  const [filter, change] = useState("");
  const [folded, fold] = useState<string[]>([]);
  const query = filter.trim().toLowerCase();
  const { resources, options: tools, onConnect, error } = useResources();
  const found = picker(agents, tools, resources, query);
  const hasAssets =
    !options &&
    !!(
      found.agents.length ||
      found.servers.size ||
      found.skills.length ||
      found.assistants.length
    );
  const connect = () =>
    onConnect?.(undefined, (t) => add("mcp", undefined, toolPreset(t)));
  function item(preset: Preset, label: string, title: string, sub?: string) {
    const op = preset.tool ? "mcp" : "agent";
    const token = op + ":" + (preset.tool?.key ?? preset.binding?.version_id);
    return (
      <button
        key={token}
        type="button"
        className="omf-tool omf-resource"
        aria-label={label}
        title={title || label}
        disabled={locked}
        draggable={!locked}
        onDragStart={(e) => {
          e.dataTransfer.effectAllowed = "copy";
          e.dataTransfer.setData(componentMime, token);
        }}
        onClick={() => add(op, undefined, preset)}
      >
        <ComponentIcon operation={op} />
        <span className="min-w-0 flex-1 text-left">
          <span className="block truncate">{preset.name}</span>
          {sub && (
            <small className="block truncate text-muted-foreground">
              {sub}
            </small>
          )}
        </span>
        <Plus size={14} />
      </button>
    );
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
            if (
              ev.key === "Enter" &&
              query &&
              !locked &&
              !ev.nativeEvent.isComposing &&
              hasAssets
            ) {
              const agent =
                found.agents[0] ??
                found.skills.find((s) => s.agents.length)?.agents[0];
              const tool = found.servers.values().next().value?.[0];
              if (agent) return add("agent", undefined, agentPreset(agent));
              if (tool) return add("mcp", undefined, toolPreset(tool));
              if (found.assistants[0])
                return add(
                  "agent",
                  undefined,
                  agentPreset(found.assistants[0]),
                );
            }
            if (
              ev.key === "Enter" &&
              matches.length &&
              !ev.nativeEvent.isComposing &&
              !locked
            )
              add(matches[0].list[0].op, matches[0].list[0].port?.key);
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
      <section className="omf-components" aria-label="可添加的组件">
        {!options && (
          <>
            {error && (
              <p className="text-xs text-destructive" role="alert">
                {error}
              </p>
            )}
            {!!found.agents.length && (
              <details
                className="omf-family"
                open={!!query || found.agents.length <= 3}
              >
                <summary>
                  已发布助手 <small>{found.agents.length}</small>
                </summary>
                {found.agents.map((a) =>
                  item(agentPreset(a), "添加助手 " + a.name, a.description),
                )}
              </details>
            )}
            {(!!found.servers.size ||
              !!found.assistants.length ||
              (!query && onConnect)) && (
              <div className="omf-resources">
                <div className="omf-category">
                  <Plug size={14} />
                  MCP{" "}
                  {onConnect && (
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
                      !!query || (found.servers.size === 1 && items.length <= 4)
                    }
                  >
                    <summary>
                      <span className="truncate">{name}</span>
                      <small>{items.length}</small>
                    </summary>
                    {items.map((tool) =>
                      item(
                        toolPreset(tool),
                        "添加工具 " + name + " / " + tool.name,
                        resources?.tools?.[tool.key]?.description || tool.name,
                      ),
                    )}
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
                        a.description,
                        Object.keys(
                          resources?.agents.find(
                            (v) => v.version_id === a.published_version,
                          )?.connections ?? {},
                        ).join("、"),
                      ),
                    )}
                  </details>
                )}
                {!tools.length && !query && onConnect && (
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
            {!!found.skills.length && (
              <details className="omf-family" open={!!query}>
                <summary>
                  技能 Skills <small>{found.skills.length}</small>
                </summary>
                {found.skills.map(({ skill, agents: available }) => (
                  <div key={skill.id} className="omf-skill">
                    <div
                      title={skill.description}
                      className="flex items-center gap-2"
                    >
                      <EntityIcon kind="skill" />
                      <span className="truncate">{skill.name}</span>
                    </div>
                    {available.length ? (
                      available.map((a) =>
                        item(
                          agentPreset(a),
                          "使用 " + skill.name + " · " + a.name,
                          a.description,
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
          </>
        )}
        {!matches.length && !hasAssets && (
          <p className="p-3 text-sm text-muted-foreground">没有匹配的组件</p>
        )}
        {matches.map(({ name, list }) => {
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
              {expanded &&
                list.map(({ op, port }) => (
                  <button
                    key={op + "." + port?.key}
                    className="omf-tool"
                    aria-label={
                      "添加" + titles[op] + (port ? "并连接" + port.label : "")
                    }
                    title={descriptions[op]}
                    disabled={locked}
                    draggable={!locked}
                    onClick={() => add(op, port?.key)}
                    onDragStart={(ev) => {
                      ev.dataTransfer.effectAllowed = "copy";
                      ev.dataTransfer.setData(
                        componentMime,
                        port ? op + "." + port.key : op,
                      );
                    }}
                  >
                    <ComponentIcon operation={op} />
                    {titles[op]}
                    {port ? (
                      <small className="ml-auto text-muted-foreground">
                        {port.label}
                      </small>
                    ) : (
                      <Plus size={14} />
                    )}
                  </button>
                ))}
            </div>
          );
        })}
      </section>
      <p>{locked ? "已锁定，解锁后可添加组件" : "拖到画布，或点击添加"}</p>
    </aside>
  );
}
