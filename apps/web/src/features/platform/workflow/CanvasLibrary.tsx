import { useState, type RefObject } from "react";
import {
  ArrowRightFromLine,
  ArrowRightToLine,
  Boxes,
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
import { descriptions, titles } from "./nodes";

const families: [string, Operation[]][] = [
  ["输入与输出", ["input", "output"]],
  ["智能体", ["agent", "stock", "packaging"]],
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
  add,
  hide,
  locked,
  options,
  reset,
}: {
  search: RefObject<HTMLInputElement | null>;
  add: (operation: Operation, key?: string) => void;
  options?: Map<Operation, Port[]>;
  reset: () => void;
  hide: () => void;
  locked: boolean;
}) {
  const [filter, change] = useState("");
  const [folded, fold] = useState<string[]>([]);
  const query = filter.trim().toLowerCase();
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
          placeholder="搜索组件"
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
        {!matches.length && (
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
