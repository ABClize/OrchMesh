import { type ReactNode, useCallback, useState } from "react";
import { JsonView, defaultStyles } from "react-json-view-lite";
import { Button } from "@/components/ui/button";
import { useCopyToClipboard } from "@/hooks/use-copy-to-clipboard";
import styles from "./json-tree.module.css";

const treeStyles = {
  ...defaultStyles,
  container: styles.root,
  basicChildStyle: styles.field,
  childFieldsContainer: styles.children,
  label: styles.label,
  clickableLabel: styles.clickableLabel,
  nullValue: styles.nullValue,
  undefinedValue: styles.nullValue,
  numberValue: styles.numberValue,
  stringValue: styles.stringValue,
  booleanValue: styles.booleanValue,
  otherValue: styles.otherValue,
  punctuation: styles.punctuation,
  collapseIcon: styles.collapseIcon,
  expandIcon: styles.expandIcon,
  collapsedContent: styles.collapsedContent,
  quotesForFieldNames: true,
  stringifyStringValues: true,
  ariaLables: { collapseJson: "收起节点", expandJson: "展开节点" },
};

/** Read the original object directly; no field projection or string parsing. */
export function JsonTree({
  data,
  actions,
}: {
  data: Record<string, unknown>;
  actions?: ReactNode;
}) {
  const { isCopied, copyToClipboard } = useCopyToClipboard();
  const [expansion, setExpansion] = useState({ depth: 4 });
  const shouldExpandNode = useCallback(
    (level: number) => level < expansion.depth,
    [expansion],
  );
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div
        role="group"
        aria-label="JSON 操作"
        className="flex flex-wrap items-center justify-end gap-2"
      >
        {actions}
        <Button
          variant="outline"
          size="sm"
          onClick={() => copyToClipboard(JSON.stringify(data, null, 2))}
        >
          {isCopied ? "已复制" : "复制 JSON"}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setExpansion({ depth: Infinity })}
        >
          全部展开
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => setExpansion({ depth: 1 })}
        >
          全部折叠
        </Button>
      </div>
      <div className="min-w-0 rounded-lg border p-3">
        <JsonView
          aria-label="JSON 结构"
          data={data}
          style={treeStyles}
          shouldExpandNode={shouldExpandNode}
          clickToExpandNode
        />
      </div>
    </div>
  );
}
