import { useState } from "react";
import { createRoot } from "react-dom/client";
import "../../src/index.css";
import "../../src/features/observation/observation.css";
import { AgentRelations } from "../../src/features/observation/AgentRelations";
import { RelationMapDetails } from "../../src/features/observation/RelationMapDetails";
import { relationFixture } from "../../src/features/observation/graphLayout.fixtures";
import { mcpRelations } from "../../src/features/observation/mcpRelations";

function LayoutAcceptance() {
  const [complex, setComplex] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const [dark, setDark] = useState(false);
  const [selection, setSelection] = useState<{
    kind: string;
    id: string;
  } | null>(null);
  const graph = relationFixture(complex);
  const mcps = mcpRelations(graph);
  const agent =
    selection?.kind === "node"
      ? graph.nodes.find((n) => n.id === selection.id)
      : undefined;
  const edge =
    selection?.kind === "edge"
      ? graph.edges.find((e) => e.id === selection.id)
      : undefined;
  const mcp =
    selection?.kind === "node"
      ? mcps.nodes.find((n) => n.id === selection.id)
      : mcps.edges.find((e) => e.id === selection?.id);
  const associated = agent ?? edge ?? mcp;
  return (
    <main
      className={dark ? "dark" : ""}
      style={{
        background: "var(--background)",
        color: "var(--foreground)",
        minHeight: "100vh",
        padding: 24,
      }}
    >
      <header
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: 16,
          alignItems: "center",
          marginBottom: 20,
        }}
      >
        <div style={{ marginRight: "auto" }}>
          <h1 style={{ fontSize: 18, fontWeight: 600 }}>
            关系布局验收 · 合成测试数据
          </h1>
          <p
            style={{
              fontSize: 12,
              color: "var(--muted-foreground)",
              marginTop: 4,
            }}
          >
            复用主应用组件；不创建任务，不调用模型或 MCP。
          </p>
        </div>
        <label>
          场景{" "}
          <select
            aria-label="测试场景"
            value={complex ? "8" : "7"}
            onChange={(e) => {
              setComplex(e.target.value === "8");
              setSelection(null);
            }}
          >
            <option value="7">7 节点 · 并行分支与共享 MCP</option>
            <option value="8">8 节点 · 多层协作、回边与自身调用</option>
          </select>
        </label>
        <button onClick={() => setNarrow(!narrow)}>
          {narrow ? "切换宽面板" : "切换窄面板"}
        </button>
        <button onClick={() => setDark(!dark)}>
          {dark ? "切换浅色" : "切换深色"}
        </button>
      </header>
      <div
        style={{
          width: narrow ? "min(100%, 760px)" : "100%",
          margin: "0 auto",
        }}
      >
        <AgentRelations
          graph={graph}
          selected={selection?.id ?? null}
          onSelect={(kind, id) =>
            setSelection(selection?.id === id ? null : { kind, id })
          }
          details={
            associated && (
              <RelationMapDetails
                graph={graph}
                agent={agent}
                edge={edge}
                mcp={mcp}
                calls={graph.calls.filter((c) =>
                  associated.task_ids.includes(c.id),
                )}
                taskLabel={() => "测试请求"}
                onNode={(id) => setSelection({ kind: "node", id })}
                onClose={() => setSelection(null)}
              />
            )
          }
        />
      </div>
    </main>
  );
}

const root = createRoot(document.getElementById("root")!);
root.render(<LayoutAcceptance />);
if (import.meta.hot) import.meta.hot.dispose(() => root.unmount());
