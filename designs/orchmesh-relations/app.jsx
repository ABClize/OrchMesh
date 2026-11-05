const { useState, useMemo, useEffect, useRef, useLayoutEffect, useId } = React;

function Icon({ name, className = "" }) {
  return (
    <svg className={`icon ${className}`} aria-hidden="true">
      <use href={`assets/icons.svg#${name}`} />
    </svg>
  );
}
function Status({ value = "completed" }) {
  const text = { completed: "已完成", executing: "执行中", failed: "调用失败" }[
    value
  ];
  return (
    <span className="status" data-status={value}>
      <Icon
        name={
          value === "failed"
            ? "alert"
            : value === "executing"
              ? "clock"
              : "check"
        }
      />
      {text}
    </span>
  );
}
function Symbol({ node }) {
  return (
    <span className={`node-symbol ${node.kind}`}>
      {node.kind === "main" ? (
        <img src="assets/orchmesh-mark.svg" alt="" />
      ) : (
        <Icon name={node.kind === "mcp" ? "plug" : "bot"} />
      )}
      {node.status !== "completed" && (
        <span className={`node-state ${node.status}`} />
      )}
    </span>
  );
}
function useDimensions(ref) {
  const [dimensions, setDimensions] = useState({ width: 720, height: 450 });
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const update = () =>
      setDimensions({
        width: element.clientWidth,
        height: element.clientHeight,
      });
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, [ref]);
  return dimensions;
}

function positionsFor(nodes, variant) {
  if (nodes.length === 3) {
    return variant === "path"
      ? { main: [0.17, 0.4], "maps-agent": [0.5, 0.4], amap: [0.83, 0.4] }
      : { main: [0.19, 0.49], "maps-agent": [0.51, 0.29], amap: [0.81, 0.59] };
  }
  return {
    main: [0.16, 0.46],
    "maps-agent": [0.49, 0.16],
    research: [0.49, 0.46],
    planner: [0.49, 0.76],
    amap: [0.83, 0.32],
    "search-mcp": [0.83, 0.7],
  };
}
function sizeFor(node) {
  return node.kind === "main" ? 60 : node.kind === "mcp" ? 40 : 48;
}
function connectionGeometry(source, target, sizeSource, sizeTarget) {
  const angle = Math.atan2(target.y - source.y, target.x - source.x);
  const from = {
    x: source.x + Math.cos(angle) * (sizeSource / 2 + 7),
    y: source.y + Math.sin(angle) * (sizeSource / 2 + 3),
  };
  const to = {
    x: target.x - Math.cos(angle) * (sizeTarget / 2 + 8),
    y: target.y - Math.sin(angle) * (sizeTarget / 2 + 3),
  };
  const distance = to.x - from.x;
  return {
    path: `M ${from.x} ${from.y} C ${from.x + distance * 0.46} ${from.y} ${to.x - distance * 0.46} ${to.y} ${to.x} ${to.y}`,
    x: (from.x + to.x) / 2,
    y: (from.y + to.y) / 2 - 10,
  };
}
function Graph({ data, variant, selection, select }) {
  const stage = useRef(null);
  const dimensions = useDimensions(stage);
  const locations = positionsFor(data.nodes, variant);
  const selectedNode = selection?.kind === "node" ? selection.id : null;
  const selectedEdge =
    selection?.kind === "edge"
      ? data.edges.find((edge) => edge.id === selection.id)
      : null;
  const relatedEdges = new Set(
    data.edges
      .filter(
        (edge) =>
          !selectedNode ||
          edge.source === selectedNode ||
          edge.target === selectedNode,
      )
      .map((edge) => edge.id),
  );
  const relatedNodes = new Set([
    selectedNode,
    ...data.edges
      .filter((edge) => relatedEdges.has(edge.id))
      .flatMap((edge) => [edge.source, edge.target]),
  ]);
  const byId = new Map(data.nodes.map((node) => [node.id, node]));
  const point = (node) => ({
    x: locations[node.id][0] * dimensions.width,
    y: locations[node.id][1] * dimensions.height,
  });
  const unique = useId().replaceAll(":", "");
  const connections = data.edges.map((edge) => {
    const source = byId.get(edge.source),
      target = byId.get(edge.target);
    return {
      edge,
      ...connectionGeometry(
        point(source),
        point(target),
        sizeFor(source),
        sizeFor(target),
      ),
    };
  });
  return (
    <div className="graph-scroll" aria-label="协作关系画布" tabIndex="0">
      <div
        className={`graph-stage ${data.nodes.length > 3 ? "complex" : ""}`}
        ref={stage}
      >
        <svg
          className="graph-lines"
          viewBox={`0 0 ${dimensions.width} ${dimensions.height}`}
          aria-hidden="true"
        >
          <defs>
            <marker
              id={`${unique}-arrow`}
              viewBox="0 0 10 10"
              refX="8"
              refY="5"
              markerWidth="5"
              markerHeight="5"
              orient="auto-start-reverse"
            >
              <path
                d="M 2 2 L 8 5 L 2 8"
                fill="none"
                stroke="#a2afc0"
                strokeWidth="1.3"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </marker>
          </defs>
          {connections.map(({ edge, path }) => {
            const running = byId.get(edge.target).status === "executing";
            const failed = byId.get(edge.target).status === "failed";
            const selected =
              selectedEdge?.id === edge.id ||
              (selectedNode && relatedEdges.has(edge.id));
            const faded =
              (selectedNode && !relatedEdges.has(edge.id)) ||
              (selectedEdge && selectedEdge.id !== edge.id);
            return (
              <g
                key={edge.id}
                className={`connection-group ${selected ? "selected" : ""} ${faded ? "faded" : ""} ${failed ? "failed" : ""}`}
              >
                <path
                  className={`connection ${edge.kind}`}
                  d={path}
                  markerEnd={`url(#${unique}-arrow)`}
                />
                {running && <path className="connection-flow" d={path} />}
              </g>
            );
          })}
        </svg>
        {data.nodes.map((node) => {
          const location = point(node);
          return (
            <button
              key={node.id}
              type="button"
              className={`graph-node ${selectedNode && !relatedNodes.has(node.id) ? "faded" : ""}`}
              style={{ left: location.x, top: location.y }}
              aria-pressed={selectedNode === node.id}
              aria-label={`${node.name}，${node.role}，查看详情`}
              onClick={() => select("node", node.id)}
            >
              <Symbol node={node} />
              <span className="node-copy">
                <span className="node-name">{node.name}</span>
                <span className="node-caption">
                  {node.kind === "mcp"
                    ? `MCP · ${node.tools.length} 个工具`
                    : node.role}
                </span>
              </span>
            </button>
          );
        })}
        {connections.map(({ edge, x, y }) => (
          <button
            key={edge.id}
            type="button"
            className="edge-count"
            style={{ left: x, top: y }}
            aria-pressed={selectedEdge?.id === edge.id}
            aria-label={`查看 ${byId.get(edge.source).name} 到 ${byId.get(edge.target).name} 的${edge.kind === "mcp" ? "调用" : "协作"}记录`}
            onClick={() => select("edge", edge.id)}
          >
            {edge.count} 次{edge.kind === "mcp" ? "调用" : "协作"}
          </button>
        ))}
      </div>
    </div>
  );
}

function Hierarchy({ data, selection, select }) {
  const root = data.nodes.find((node) => node.kind === "main");
  const agents = data.nodes.filter((node) => node.kind === "agent");
  const row = (node) => (
    <button
      className="outline-node"
      aria-pressed={selection?.kind === "node" && selection.id === node.id}
      onClick={() => select("node", node.id)}
      aria-label={`${node.name}，${node.role}，查看详情`}
    >
      <Symbol node={node} />
      <span className="outline-copy">
        <strong>{node.name}</strong>
        <small>{node.role}</small>
      </span>
      <span className="outline-count">{node.count} 个任务</span>
    </button>
  );
  return (
    <div className="hierarchy" aria-label="分层协作关系">
      {row(root)}
      <ul className="outline-children">
        {agents.map((agent) => {
          const services = data.edges.filter(
            (edge) => edge.source === agent.id && edge.kind === "mcp",
          );
          return (
            <li className="outline-child" key={agent.id}>
              {row(agent)}
              <div className="outline-services">
                {services.map((edge) => {
                  const service = data.nodes.find(
                    (node) => node.id === edge.target,
                  );
                  return (
                    <button
                      key={service.id}
                      className="service-ref"
                      data-status={service.status}
                      aria-pressed={selection?.id === service.id}
                      onClick={() => select("node", service.id)}
                      aria-label={`${agent.name} 调用 ${service.name}，${edge.count} 次，查看 MCP 详情`}
                    >
                      <Icon
                        name={service.status === "failed" ? "alert" : "plug"}
                      />
                      <span>{service.name}</span>
                      <small>{edge.count} 次调用</small>
                    </button>
                  );
                })}
              </div>
              {services.some(
                (edge) =>
                  data.edges.filter((item) => item.target === edge.target)
                    .length > 1,
              ) && (
                <p className="outline-shared">与其他智能体共用同一 MCP 连接</p>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function ToolList({ tools, status }) {
  const [expanded, setExpanded] = useState(null);
  return (
    <ul className="tool-list" aria-label="调用过的工具">
      {tools.map((tool, index) => (
        <li key={tool.name}>
          <button
            className="tool-row"
            aria-expanded={expanded === tool.name}
            onClick={() =>
              setExpanded(expanded === tool.name ? null : tool.name)
            }
          >
            <span>
              <span className="tool-label">{tool.label}</span>
              <span className="tool-code" title={tool.name}>
                {tool.name}
              </span>
            </span>
            <span className="tool-count">
              {tool.count}
              <Icon
                name={status === "failed" && index === 0 ? "alert" : "check"}
              />
            </span>
          </button>
          {expanded === tool.name && (
            <div className="tool-history" aria-label={`${tool.label} 调用状态`}>
              {Array.from({ length: tool.count }, (_, i) => (
                <div key={i}>
                  <span>调用 {i + 1}</span>
                  <Status
                    value={
                      status === "failed" && index === 0 && i === 0
                        ? "failed"
                        : status === "executing" &&
                            index === 0 &&
                            i === tool.count - 1
                          ? "executing"
                          : "completed"
                    }
                  />
                </div>
              ))}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

function Inspector({ data, selection, select, close }) {
  const edge =
    selection.kind === "edge"
      ? data.edges.find((item) => item.id === selection.id)
      : null;
  const node =
    selection.kind === "node"
      ? data.nodes.find((item) => item.id === selection.id)
      : null;
  if (!edge && !node) return null;
  const related = node
    ? data.edges.filter((item) => item.source === node.id)
    : [];
  const sources = node
    ? data.edges
        .filter((item) => item.target === node.id)
        .map((item) =>
          data.nodes.find((candidate) => candidate.id === item.source),
        )
    : [];
  const target = edge
    ? data.nodes.find((item) => item.id === edge.target)
    : null;
  const source = edge
    ? data.nodes.find((item) => item.id === edge.source)
    : null;
  const status = (node ?? target).status;
  return (
    <aside className="inspector" aria-label="关系详情">
      <button
        className="inspector-close"
        aria-label="关闭关系详情"
        onClick={close}
      >
        <Icon name="close" />
      </button>
      <div className="inspector-head">
        <div
          className={`inspector-type ${node?.kind === "mcp" || edge?.kind === "mcp" ? "mcp" : ""}`}
        >
          {node?.role ?? (edge.kind === "mcp" ? "MCP 调用" : "任务委派")}
        </div>
        <div className="inspector-heading">
          {node?.kind === "mcp" && <Icon name="plug" />}
          <h2>{node?.name ?? `${source.name} → ${target.name}`}</h2>
        </div>
        <p className="inspector-description">
          {node?.description ??
            (edge.kind === "mcp"
              ? `${source.name} 通过 ${target.name} 完成工具调用。`
              : `${source.name} 将任务交给 ${target.name} 执行。`)}
        </p>
        <div className="inspector-facts">
          <div>
            <strong>{node?.count ?? edge.count}</strong>
            <span>
              {node?.kind === "mcp" || edge?.kind === "mcp"
                ? "次工具调用"
                : "个任务"}
            </span>
          </div>
          {node?.tools && (
            <div>
              <strong>{node.tools.length}</strong>
              <span>个工具</span>
            </div>
          )}
        </div>
      </div>
      <div className="inspector-content">
        {node?.kind === "mcp" ? (
          <>
            <h3 className="section-label">
              <span>调用记录</span>
              <Status value={status} />
            </h3>
            <ToolList key={node.id} tools={node.tools} status={status} />
            {sources.length > 1 && (
              <p className="inspector-description">
                由 {sources.map((item) => item.name).join("、")} 共用
              </p>
            )}
          </>
        ) : node ? (
          <>
            <h3 className="section-label">
              <span>{node.kind === "main" ? "协作任务" : "本次任务"}</span>
              <Status value={status} />
            </h3>
            <p className="task-excerpt">
              {node.kind === "main"
                ? "查询合肥天气与通勤，委派给有相应工具能力的智能体。"
                : node.description}
            </p>
            <h3 className="section-label">
              {node.kind === "main" ? "交给谁执行" : "实际调用的 MCP"}
            </h3>
            {related.map((item) => {
              const next = data.nodes.find(
                (candidate) => candidate.id === item.target,
              );
              return (
                <button
                  className="related-node"
                  key={item.id}
                  onClick={() => select("node", next.id)}
                >
                  <span>
                    <Icon name={next.kind === "mcp" ? "plug" : "bot"} />
                    {next.name}
                  </span>
                  <span className="related-count">
                    {item.count} 次<Icon name="chevron" />
                  </span>
                </button>
              );
            })}
          </>
        ) : (
          <>
            <h3 className="section-label">
              <span>这条关系</span>
              <Status value={status} />
            </h3>
            <button
              className="related-node"
              onClick={() => select("node", source.id)}
            >
              <span>{source.name}</span>
              <Icon name="chevron" />
            </button>
            <button
              className="related-node"
              onClick={() => select("node", target.id)}
            >
              <span>{target.name}</span>
              <Icon name="chevron" />
            </button>
            <p className="inspector-description">
              {edge.count} 次
              {edge.kind === "mcp"
                ? "工具调用。选中 MCP 可查看所有调用过的工具。"
                : "协作任务。选中智能体可查看任务与工具关系。"}
            </p>
          </>
        )}
      </div>
    </aside>
  );
}

function RelationPanel({
  variant,
  scenario = "actual",
  simulatedStatus = "completed",
  artboard = false,
}) {
  const [selection, setSelection] = useState({ kind: "node", id: "amap" });
  const [scope, setScope] = useState("request");
  const data = useMemo(() => {
    const source = scenario === "actual" ? actualScenario : complexScenario;
    return {
      ...source,
      nodes: source.nodes.map((node) => ({
        ...node,
        status: node.id === "amap" ? simulatedStatus : node.status,
      })),
    };
  }, [scenario, simulatedStatus]);
  const select = (kind, id) =>
    setSelection((previous) =>
      previous?.kind === kind && previous.id === id ? null : { kind, id },
    );
  const agents = data.nodes.filter((node) => node.kind !== "mcp").length;
  const mcps = data.nodes.length - agents;
  const demo = scenario !== "actual" || simulatedStatus !== "completed";
  return (
    <section
      className={`product-shell variant-${variant} ${artboard ? "artboard" : ""}`}
      aria-label={`${designVariants.find((item) => item.id === variant).title}原型`}
      data-screen-label={
        designVariants.find((item) => item.id === variant).title
      }
    >
      <header className="product-header">
        <div>
          <div className="context-line">
            <span>会话详情</span>
            <Icon name="chevron" />
            <span>{data.title}</span>
          </div>
          <div className="product-title">
            <h1>协作关系</h1>
            <span className="context-title">任务委派与工具调用</span>
          </div>
        </div>
        <div className="product-header-right">
          <div className="scope-toggle" role="radiogroup" aria-label="关系范围">
            <button
              role="radio"
              aria-checked={scope === "request"}
              onClick={() => setScope("request")}
            >
              当前请求
            </button>
            <button
              role="radio"
              aria-checked={scope === "conversation"}
              onClick={() => setScope("conversation")}
            >
              整个会话
            </button>
          </div>
          <Status value={simulatedStatus} />
        </div>
      </header>
      <div className={`panel-body ${!selection ? "without-inspector" : ""}`}>
        <div className="graph-area">
          <div className="graph-meta">
            <strong>{agents} 个智能体</strong>
            <span className="meta-sep" />
            <span>{mcps} 个 MCP</span>
            {scenario !== "actual" && (
              <>
                <span className="meta-sep" />
                <span>含共享连接</span>
              </>
            )}
          </div>
          {variant === "outline" ? (
            <Hierarchy data={data} selection={selection} select={select} />
          ) : (
            <Graph
              data={data}
              variant={variant}
              selection={selection}
              select={select}
            />
          )}
          <div className="graph-footer">
            <div className="graph-key">
              <span>
                <i className="key-line" />
                任务委派
              </span>
              <span>
                <i className="key-line dashed" />
                MCP 调用
              </span>
            </div>
            <span>点选节点或连线查看详情</span>
          </div>
        </div>
        {selection && (
          <Inspector
            data={data}
            selection={selection}
            select={(kind, id) => setSelection({ kind, id })}
            close={() => setSelection(null)}
          />
        )}
      </div>
      <footer className="panel-footer">
        <span>
          {scope === "request" ? "当前请求" : "整个会话"} · {data.note}
        </span>
        {demo ? (
          <span className="demo-marker">
            <Icon name="alert" />
            {scenario !== "actual" ? "演示数据" : "状态模拟"}
            ，不代表历史运行状态
          </span>
        ) : (
          <span>仅展示实际发生的调用</span>
        )}
      </footer>
    </section>
  );
}

function DesignApp() {
  const parameters = new URLSearchParams(location.search);
  const [variant, setVariant] = useState(() =>
    designVariants.some((item) => item.id === parameters.get("variant"))
      ? parameters.get("variant")
      : "map",
  );
  const [scenario, setScenario] = useState(
    parameters.get("scenario") === "complex" ? "complex" : "actual",
  );
  const [status, setStatus] = useState("completed");
  const [compare, setCompare] = useState(false);
  const [notes, setNotes] = useState(false);
  useEffect(() => {
    const next = new URL(location.href);
    next.searchParams.set("variant", variant);
    next.searchParams.set("scenario", scenario);
    history.replaceState(null, "", next);
  }, [variant, scenario]);
  const selectedVariant = designVariants.find((item) => item.id === variant);
  return (
    <>
      <header className="design-top">
        <div className="design-brand">
          <img src="assets/orchmesh-mark.svg" alt="OrchMesh" />
          <span>OrchMesh</span>
          <span className="slash">/</span>
          <span className="quiet">关系图设计</span>
        </div>
        <div className="design-top-actions">
          <span className="prototype-label">可交互原型</span>
          <button
            className="text-button"
            aria-expanded={notes}
            onClick={() => {
              setCompare(false);
              setNotes(!notes);
            }}
          >
            <Icon name="file" />
            设计说明
          </button>
        </div>
      </header>
      {compare ? (
        <div className="compare-view">
          <button className="compare-exit" onClick={() => setCompare(false)}>
            返回交互预览
          </button>
          <DesignCanvas>
            <DCSection
              id="relations"
              title="协作关系 · 三种阅读方式"
              subtitle="点选节点查看详情，双击画板空白处可放大；这是设计探索，不连接主应用。"
            >
              {designVariants.map((item) => (
                <DCArtboard
                  key={item.id}
                  id={item.id}
                  label={item.title}
                  width={1080}
                  height={840}
                >
                  <RelationPanel
                    variant={item.id}
                    scenario={scenario}
                    simulatedStatus={status}
                    artboard
                  />
                </DCArtboard>
              ))}
            </DCSection>
          </DesignCanvas>
        </div>
      ) : (
        <main className="workbench">
          {notes && (
            <section className="design-note">
              <div>
                <h2>先让关系清楚，再让细节出现</h2>
                <p>
                  以项目现有的浅色、Geist、Lucide
                  图标和品牌为基础。主智能体、协作智能体与 MCP
                  分别表达身份；选中与运行状态独立表达。点选节点或连线可以查看详情。记录示例来自
                  11 月 5 日的高德调用；复杂场景与状态切换只用于检查设计表现。
                </p>
              </div>
              <button aria-label="关闭设计说明" onClick={() => setNotes(false)}>
                <Icon name="close" />
              </button>
            </section>
          )}
          <div className="design-controls">
            <div className="variant-tabs" role="tablist" aria-label="设计方向">
              {designVariants.map((item) => (
                <button
                  role="tab"
                  aria-selected={variant === item.id}
                  aria-controls="design-preview"
                  key={item.id}
                  onClick={() => setVariant(item.id)}
                >
                  <Icon name={item.icon} />
                  {item.title}
                </button>
              ))}
            </div>
            <div className="preview-controls">
              <label className="preview-select">
                场景
                <select
                  value={scenario}
                  onChange={(event) => setScenario(event.target.value)}
                  aria-label="预览场景"
                >
                  <option value="actual">记录示例</option>
                  <option value="complex">复杂协作 · 演示</option>
                </select>
              </label>
              <label className="preview-select">
                状态
                <select
                  value={status}
                  onChange={(event) => setStatus(event.target.value)}
                  aria-label="状态演示"
                >
                  <option value="completed">已完成</option>
                  <option value="executing">执行中 · 模拟</option>
                  <option value="failed">失败 · 模拟</option>
                </select>
              </label>
              <button
                className="compare-button"
                onClick={() => setCompare(true)}
              >
                <Icon name="grid" />
                并排比较
              </button>
            </div>
          </div>
          <div id="design-preview" role="tabpanel">
            <RelationPanel
              variant={variant}
              scenario={scenario}
              simulatedStatus={status}
            />
          </div>
          <div className="variant-caption">
            <span className="caption-number">
              0{designVariants.indexOf(selectedVariant) + 1}
            </span>
            <strong>{selectedVariant.title}</strong>
            <span>{selectedVariant.description}</span>
          </div>
        </main>
      )}
    </>
  );
}
ReactDOM.createRoot(document.getElementById("root")).render(<DesignApp />);
