import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import {
  getViewportForBounds,
  Background,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  SelectionMode,
  useReactFlow,
  useViewport,
  type Edge,
  type NodeChange,
  type XYPosition,
} from "@xyflow/react";
import {
  CopyPlus,
  Grid2X2,
  LayoutDashboard,
  Maximize,
  Minus,
  PanelLeftOpen,
  Plus,
  StickyNote,
  Trash2,
  Unplug,
  Workflow,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import type { components } from "@/lib/api-schema";
import type { PublishedAgent } from "../catalog";
import { CanvasLibrary, componentMime } from "./CanvasLibrary";
import { useLibraryPreferences } from "./LibraryPreferences";
import {
  resolvePreset,
  agentPreset,
  toolPreset,
  flowPreset,
  presetOp,
  presetToken,
  type Preset,
} from "./resourcePicker";
import { useResources } from "./ToolAccess";
import { ComponentCard, type CardNode } from "./ComponentCard";
import {
  arrange,
  executionOrder,
  cardWidth,
  duplicate,
  endpoints,
  wires,
  matches,
  newConnection,
  type Socket,
} from "./canvasGraph";
import {
  commonSteps,
  connect,
  connectionError,
  createNode,
  previousResult,
  disconnect,
  issues,
  operations,
  removeNodes,
} from "./nodes";
import type { GraphNode, Operation, WorkflowGraph } from "./types";
import "@xyflow/react/dist/style.css";
import "./canvas.css";

type Props = {
  graph: WorkflowGraph;
  onChange: (graph: WorkflowGraph) => void;
  selected: string | null;
  onSelect: (id: string | null) => void;
  agents: PublishedAgent[];
  locked: boolean;
  onRun: (scope: "only" | "until", target: string) => void;
  onInspect?: (id: string) => void;
  steps: components["schemas"]["WorkflowStep"][];
};

const nodeTypes = { component: ComponentCard };
const fit = {
  padding: { x: "38px", top: "78px", bottom: "66px" } as const,
  maxZoom: 1.05,
};
const grid = 16;

function ZoomControls({
  manual,
  fitAll,
}: {
  manual: () => void;
  fitAll: () => void;
}) {
  const view = useReactFlow();
  const { zoom } = useViewport();
  return (
    <Panel position="bottom-right" className="omf-actions">
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="缩小"
        title="缩小"
        onClick={() => {
          manual();
          void view.zoomOut();
        }}
      >
        <Minus />
      </Button>
      <Button
        variant="ghost"
        size="sm"
        title="恢复 100% · 0"
        aria-label="恢复 100%"
        onClick={() => {
          manual();
          void view.zoomTo(1);
        }}
      >
        {Math.round(zoom * 100)}%
      </Button>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="放大"
        title="放大"
        onClick={() => {
          manual();
          void view.zoomIn();
        }}
      >
        <Plus />
      </Button>
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="适应画布"
        title="适应画布 · 1"
        onClick={fitAll}
      >
        <Maximize />
      </Button>
    </Panel>
  );
}

// React Flow owns viewport and drag gestures. Only completed edits enter
// the draft so that moving a group is a single undoable operation.
function WorkArea({
  graph,
  onChange,
  selected,
  onSelect,
  agents,
  locked,
  onRun,
  onInspect,
  steps,
}: Props) {
  const { options: tools, resources } = useResources();
  const flows = resources?.subflows;
  const preferences = useLibraryPreferences();
  const view = useReactFlow<CardNode>();
  const pane = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const clipboard = useRef<GraphNode[]>([]);
  const [library, showLibrary] = useState(() => window.innerWidth >= 900);
  const [notice, tell] = useState("");
  const [snap, setSnap] = useState(false);
  const [armed, arm] = useState<{ socket: Socket; graph: WorkflowGraph }>();
  const active = armed?.graph === graph && !locked ? armed.socket : undefined;
  const [dragSocket, drag] = useState<Socket>();
  const [multi, setMulti] = useState<string[]>([]);
  const [activeEdges, selectEdges] = useState<string[]>([]);
  const [positions, move] = useState<Map<string, XYPosition>>(new Map());
  const [sizes, measure] = useState<
    Map<string, { width: number; height: number }>
  >(new Map());
  const ids = selected
    ? [selected]
    : multi.filter((id) => graph.nodes.some((node) => node.id === id));
  const chosen = graph.nodes.filter((n) => ids.includes(n.id));
  const problems = useMemo(() => issues(graph), [graph]);
  const choices = useMemo(
    () =>
      active
        ? matches(graph, active, [
            ...agents.map(agentPreset),
            ...tools.map(toolPreset),
            ...(flows ?? []).map(flowPreset),
          ])
        : undefined,
    [active, graph, agents, tools, flows],
  );
  const [showFields, setShowFields] = useState(false);
  const simple =
    graph.nodes.some(
      (n) => n.operation === "agent" || n.operation === "human",
    ) &&
    graph.nodes.every(
      (n) =>
        (commonSteps.includes(n.operation) || n.operation === "note") &&
        !n.when &&
        !n.needs?.length,
    );
  const overview = simple && !showFields && !active && !dragSocket;
  const edges = useMemo(
    () => (overview ? executionOrder(graph) : wires(graph)),
    [graph, overview],
  );
  const byId = new Map(steps.map((step) => [step.id, step]));
  const links = edges.map((edge) => {
    const skipped = [edge.source, edge.target].some(
      (id) => byId.get(id)?.status === "skipped",
    );
    const highlighted = activeEdges.includes(edge.id);
    const related = ids.includes(edge.target) || ids.includes(edge.source);
    return {
      ...edge,
      selected: highlighted,
      style: {
        ...edge.style,
        opacity: skipped
          ? 0.38
          : ids.length && !related && !highlighted
            ? 0.42
            : 1,
        strokeDasharray: skipped ? "6 5" : edge.style?.strokeDasharray,
        strokeWidth: highlighted ? 4 : related ? 2.8 : 2,
      },
    };
  });
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => tell(""), 3000);
    return () => window.clearTimeout(timer);
  }, [notice]);
  const automatic = useRef(true);
  const measured =
    graph.nodes.length > 0 && graph.nodes.every((n) => sizes.get(n.id)?.height);
  function fitAll() {
    automatic.current = true;
    void view.fitView(fit);
  }
  // React Flow's initial fit may run as soon as the first dynamic card measures.
  // Wait for the complete graph, then follow changes to the available space.
  useEffect(() => {
    const container = pane.current;
    if (!container || !measured || !view.viewportInitialized) return;
    let frame = 0;
    const fitPane = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!automatic.current) return;
        const nodes = view.getNodes();
        if (!nodes.length || !nodes.every((n) => n.measured?.height)) return;
        const { clientWidth: w, clientHeight: h } = container;
        if (w && h)
          void view.setViewport(
            getViewportForBounds(
              view.getNodesBounds(nodes),
              w,
              h,
              0.12,
              fit.maxZoom,
              fit.padding,
            ),
          );
      });
    };
    const observer = new ResizeObserver(fitPane);
    observer.observe(container);
    fitPane();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [view, measured]);

  // Opening the inspector may narrow the canvas after a card is clicked.
  // Keep the selected card reachable without resetting the user's zoom.
  useEffect(() => {
    const container = pane.current;
    if (!selected || !container) return;
    let frame = 0;
    const observer = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (automatic.current) return;
        const node = view.getNode(selected);
        if (!node?.measured?.height || node.dragging) return;
        const bounds = container.getBoundingClientRect();
        const center = {
          x: node.position.x + cardWidth / 2,
          y: node.position.y + node.measured.height / 2,
        };
        const p = view.flowToScreenPosition(center);
        if (
          p.x < bounds.left ||
          p.x > bounds.right ||
          p.y < bounds.top ||
          p.y > bounds.bottom
        ) {
          void view.setCenter(center.x, center.y, { zoom: view.getZoom() });
        }
      });
    });
    observer.observe(container);
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [selected, view]);

  function choose(next: string[]) {
    arm(undefined);
    setMulti(next.length > 1 ? next : []);
    onSelect(next.length === 1 ? next[0] : null);
  }
  function attempt(from: Socket, to: Socket) {
    const [a, b] = from.side === "source" ? [from, to] : [to, from];
    const args: [string, string, string, string] = [
      a.nodeId,
      a.key,
      b.nodeId,
      b.key,
    ];
    return {
      args,
      problem:
        a.side === b.side
          ? "请将输出端口连接到输入端口"
          : connectionError(graph, ...args),
    };
  }
  function activate(pin: Socket) {
    if (locked) return;
    tell("");
    if (!active) {
      arm({ graph, socket: pin });
      if (window.innerWidth >= 900) showLibrary(true);
      return;
    }
    arm(undefined);
    if (
      active.nodeId === pin.nodeId &&
      active.key === pin.key &&
      active.side === pin.side
    )
      return;
    const { args, problem } = attempt(active, pin);
    if (problem) tell(problem);
    else commit(connect(graph, ...args));
  }
  function commit(next: WorkflowGraph) {
    if (locked) return;
    if (next.nodes.length > 64) {
      tell("每个工作流最多 64 个组件");
      return;
    }
    if (next !== graph) onChange(next);
  }
  function remove(targets: string[], edges: Edge[] = []) {
    if (locked || (!targets.length && !edges.length)) return;
    const base = edges.reduce(
      (g, edge) => disconnect(g, ...endpoints(edge)),
      graph,
    );
    commit(targets.length ? removeNodes(base, targets) : base);
    selectEdges([]);
    choose([]);
  }
  function copy(nodes: GraphNode[]) {
    if (locked || !nodes.length) return;
    const created = duplicate(graph.nodes, nodes);
    if (!created.length) {
      tell("输入和交付结果各限一个，无法创建副本");
      return;
    }
    if (created.length + graph.nodes.length > 64) {
      tell("每个工作流最多 64 个组件");
      return;
    }
    commit({ ...graph, nodes: [...graph.nodes, ...created] });
    selectEdges([]);
    choose(created.map((n) => n.id));
    if (created.length < nodes.length) tell("已跳过唯一的输入和交付结果");
  }
  function insert(
    op: Operation,
    key?: string,
    at?: XYPosition,
    preset?: Preset,
  ) {
    if (locked || !operations.includes(op)) return;
    const token = preset ? presetToken(preset) : op;
    if ((active || key) && !choices?.get(token)?.some((p) => p.key === key)) {
      tell("端口已变化，请重新选择");
      return;
    }
    if (window.innerWidth < 900) showLibrary(false);
    const { nodes } = graph;
    if (op === "input" || op === "output") {
      const prior = nodes.find((n) => n.operation === op);
      if (prior) {
        choose([prior.id]);
        automatic.current = false;
        void view.fitView({ ...fit, nodes: [prior] });
        tell("此组件只能添加一次，已定位已有组件");
        return;
      }
    }
    if (nodes.length >= 64) {
      tell("每个工作流最多 64 个组件");
      return;
    }
    const bounds = pane.current!.getBoundingClientRect();
    const point = view.screenToFlowPosition(
      at ?? {
        x: bounds.left + bounds.width / 2,
        y: bounds.top + bounds.height / 2,
      },
    );
    const round = (n: number) =>
      snap ? Math.round(n / grid) * grid : Math.round(n);
    const node = createNode(
      op,
      round(point.x - cardWidth / 2),
      round(point.y - (at ? 22 : 102)),
      nodes,
    );
    if (preset) Object.assign(node, preset);
    const prior = previousResult(graph, node, active ? null : ids);
    if (!at) {
      const origin = prior ?? nodes.find((n) => n.id === active?.nodeId);
      if (origin) {
        node.x = origin.x + (prior || active?.side === "source" ? 384 : -384);
        node.y = origin.y;
      }
      while (
        nodes.some(
          (n) =>
            Math.abs(n.x - node.x) < cardWidth + 25 &&
            node.y < n.y + (sizes.get(n.id)?.height ?? 260) + 34 &&
            n.y < node.y + 290,
        )
      ) {
        if (origin) node.y += 96;
        else node.x += 368;
      }
    }
    const draft = { ...graph, nodes: [...nodes, node] };
    commit(
      active && key
        ? connect(draft, ...newConnection(active, node.id, key))
        : draft,
    );
    if (prior)
      tell("已连接「" + prior.name + "」的成果，可在节点中调整传入字段");
    preferences?.remember(token);
    choose([node.id]);
    selectEdges([]);
    if (!at && nodes.length)
      requestAnimationFrame(() => {
        const width = pane.current?.clientWidth ?? 0;
        const all = [...nodes, node];
        const span =
          Math.max(...all.map((n) => n.x)) -
          Math.min(...all.map((n) => n.x)) +
          cardWidth;
        // When the whole graph would be unreadably small, focus the new card
        // and, if connected through the picker, its immediate neighbor.
        const focus =
          span * 0.56 > width - 76
            ? all.filter((n) => n === node || n.id === active?.nodeId)
            : all;
        automatic.current = focus === all;
        void view.fitView({ ...fit, nodes: focus });
      });
  }
  const nodes: CardNode[] = graph.nodes.map((node) => ({
    id: node.id,
    type: "component",
    ariaLabel: node.name,
    position: positions.get(node.id) ?? { x: node.x, y: node.y },
    measured: sizes.get(node.id),
    selected: ids.includes(node.id),
    style: { width: cardWidth },
    data: {
      overview,
      node,
      agents,
      locked,
      active: active ?? dragSocket,
      activate,
      compatible: (pin) => {
        const origin = active ?? dragSocket;
        return !!origin && !attempt(origin, pin).problem;
      },
      multiple: ids.length > 1,
      problem: problems.find((p) => p.id === node.id)?.message,
      step: byId.get(node.id),
      edit: () => choose([node.id]),
      inspect: () => (onInspect ? onInspect(node.id) : choose([node.id])),
      remove: () => remove([node.id]),
      run: (scope) => onRun(scope, node.id),
      clone: () => copy([node]),
      update: (patch) =>
        commit({
          ...graph,
          nodes: graph.nodes.map((n) =>
            n.id === node.id ? { ...n, ...patch } : n,
          ),
        }),
    },
  }));
  function handleNodes(changes: NodeChange<CardNode>[]) {
    const selectedChanges = changes.filter((c) => c.type === "select");
    if (selectedChanges.length) {
      const next = new Set(ids);
      for (const change of selectedChanges) {
        if (change.selected) next.add(change.id);
        else next.delete(change.id);
      }
      choose([...next]);
    }
    const dimensions = changes.filter((c) => c.type === "dimensions");
    if (dimensions.length)
      measure((prev) => {
        const next = new Map(prev);
        for (const c of dimensions)
          if (c.dimensions) next.set(c.id, c.dimensions);
        return next;
      });
    const updates = changes.filter((c) => c.type === "position");
    if (!updates.length || locked) return;
    const next = new Map(positions);
    for (const c of updates) if (c.position) next.set(c.id, c.position);
    if (updates.some((c) => c.dragging)) {
      move(next);
      return;
    }
    move(new Map());
    const changed = graph.nodes.map((node) => {
      const p = next.get(node.id);
      if (!p) return node;
      return { ...node, x: Math.round(p.x), y: Math.round(p.y) };
    });
    if (
      changed.some(
        (n, i) => n.x !== graph.nodes[i].x || n.y !== graph.nodes[i].y,
      )
    )
      commit({ ...graph, nodes: changed });
  }
  function shortcuts(e: KeyboardEvent) {
    if (
      e.nativeEvent.isComposing ||
      (e.target instanceof HTMLElement &&
        e.target.closest("input,textarea,select,[contenteditable]"))
    )
      return;
    const key = e.key.toLowerCase();
    if (e.ctrlKey || e.metaKey) {
      if (key === "a") choose(graph.nodes.map((n) => n.id));
      else if (key === "d") copy(chosen);
      else if (key === "c" && chosen.length) {
        clipboard.current = chosen;
        tell("已复制 " + chosen.length + " 个组件");
      } else if (key === "v" && clipboard.current.length)
        copy(clipboard.current);
      else return;
    } else if (key === "escape" && active) {
      arm(undefined);
      e.stopPropagation();
    } else if (key === "backspace" || key === "delete")
      remove(
        ids,
        links.filter((e) => e.selected),
      );
    else if (key === "1") fitAll();
    else if (key === "0") {
      automatic.current = false;
      void view.zoomTo(1);
    } else if (key === "/") {
      showLibrary(true);
      requestAnimationFrame(() => search.current?.focus());
    } else return;
    e.preventDefault();
  }
  return (
    <div className="omf-workarea" onKeyDown={shortcuts}>
      {library && (
        <CanvasLibrary
          search={search}
          locked={locked}
          agents={agents}
          add={(op, key, preset) => insert(op, key, undefined, preset)}
          options={choices}
          reset={() => arm(undefined)}
          hide={() => showLibrary(false)}
        />
      )}
      <div
        className="omf-canvas"
        ref={pane}
        role="region"
        tabIndex={0}
        aria-label="流程画布"
        onDragOver={(ev) => {
          if (!locked && ev.dataTransfer.types.includes(componentMime)) {
            ev.preventDefault();
            ev.dataTransfer.dropEffect = "copy";
          }
        }}
        onDrop={(ev) => {
          ev.preventDefault();
          const [token, key] = ev.dataTransfer
            .getData(componentMime)
            .split("|");
          const at = { x: ev.clientX, y: ev.clientY };
          if (token.includes(":")) {
            const preset = resolvePreset(token, agents, tools, flows);
            if (preset) insert(presetOp(preset), key, at, preset);
            else tell("组件已不可用，请重新选择");
            return;
          }
          insert(token as Operation, key, at);
        }}
      >
        <ReactFlow<CardNode>
          nodes={nodes}
          edges={links}
          nodeTypes={nodeTypes}
          onMoveStart={(event) => {
            if (event) automatic.current = false;
          }}
          onNodeDragStart={() => {
            // Deselecting another card can close the inspector during the drag.
            // Keep the pointer and the cards in the same coordinate system.
            automatic.current = false;
          }}
          maxZoom={2}
          minZoom={0.12}
          attributionPosition="bottom-left"
          selectionMode={SelectionMode.Partial}
          selectNodesOnDrag={false}
          snapToGrid={snap}
          snapGrid={[grid, grid]}
          nodesDraggable={!locked}
          nodesConnectable={!locked}
          edgesReconnectable={!locked}
          deleteKeyCode={null}
          connectOnClick={false}
          connectionDragThreshold={4}
          onConnectStart={(_, s) => {
            arm(undefined);
            if (s.nodeId && s.handleId && s.handleType)
              drag({ nodeId: s.nodeId, side: s.handleType, key: s.handleId });
          }}
          onNodesChange={handleNodes}
          onEdgesChange={(changes) => {
            const next = new Set(activeEdges);
            for (const c of changes)
              if (c.type === "select") {
                if (c.selected) next.add(c.id);
                else next.delete(c.id);
              }
            selectEdges([...next]);
          }}
          onPaneClick={() => {
            choose([]);
            selectEdges([]);
            pane.current?.focus();
          }}
          onNodeDoubleClick={(ev, node) => {
            if ((ev.target as Element).closest(".nodrag,button")) return;
            choose([node.id]);
            automatic.current = false;
            void view.fitView({ ...fit, nodes: [node] });
          }}
          onEdgeDoubleClick={
            overview ? undefined : (_, edge) => remove([], [edge])
          }
          onConnect={(edge) => commit(connect(graph, ...endpoints(edge)))}
          onReconnect={(before, after) => {
            const base = disconnect(graph, ...endpoints(before));
            const next = connect(base, ...endpoints(after));
            if (next !== base) commit(next);
          }}
          isValidConnection={(edge) =>
            !locked && !connectionError(graph, ...endpoints(edge))
          }
          onConnectEnd={(_, state) => {
            drag(undefined);
            const from = state.fromHandle;
            if (!state.toHandle && from?.id && from.type) {
              arm({
                graph,
                socket: { nodeId: from.nodeId, side: from.type, key: from.id },
              });
              showLibrary(true);
            }
            if (state.isValid === false && state.fromHandle && state.toHandle) {
              const [a, b] =
                state.fromHandle.type === "source"
                  ? [state.fromHandle, state.toHandle]
                  : [state.toHandle, state.fromHandle];
              tell(
                connectionError(
                  graph,
                  a.nodeId,
                  a.id ?? "",
                  b.nodeId,
                  b.id ?? "",
                ) || "请将输出端口连接到输入端口",
              );
            }
          }}
        >
          <Background
            gap={grid}
            size={1.2}
            color="color-mix(in srgb, var(--muted-foreground) 38%, transparent)"
          />
          {!nodes.length && (
            <div className="omf-empty">
              <Workflow />
              <strong>添加第一个组件</strong>
              <p>从组件库拖入工作流输入，连接到下游组件。</p>
            </div>
          )}
          <Panel position="top-left" className="omf-actions">
            {!library && (
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label="展开组件库"
                title="展开组件库 · /"
                onClick={() => showLibrary(true)}
              >
                <PanelLeftOpen />
              </Button>
            )}
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="添加画布便签"
              title="添加便签"
              disabled={locked}
              onClick={() => insert("note")}
            >
              <StickyNote />
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              aria-label="自动排版"
              title="自动排版"
              disabled={locked || !nodes.length}
              onClick={() => {
                commit(arrange(graph, (id) => sizes.get(id)?.height));
                requestAnimationFrame(fitAll);
              }}
            >
              <LayoutDashboard />
            </Button>
            <Button
              size="icon-sm"
              variant={snap ? "selected" : "ghost"}
              aria-label="吸附网格"
              title="吸附网格"
              aria-pressed={snap}
              disabled={locked}
              onClick={() => setSnap(!snap)}
            >
              <Grid2X2 />
            </Button>
            {simple && (
              <Button
                size="sm"
                variant={overview ? "ghost" : "selected"}
                aria-pressed={!overview}
                title="切换执行顺序和可编辑的字段连线"
                onClick={() => {
                  arm(undefined);
                  selectEdges([]);
                  setShowFields(overview);
                }}
              >
                字段连线
              </Button>
            )}
          </Panel>
          <ZoomControls
            manual={() => {
              automatic.current = false;
            }}
            fitAll={fitAll}
          />
          {!locked && ids.length > 1 && (
            <Panel position="bottom-left" className="omf-actions">
              <Button size="sm" variant="ghost" onClick={() => copy(chosen)}>
                <CopyPlus />
                创建副本
              </Button>
              <Button size="sm" variant="ghost" onClick={() => remove(ids)}>
                <Trash2 />
                删除 {ids.length} 项
              </Button>
            </Panel>
          )}
          {!locked && !ids.length && links.some((e) => e.selected) && (
            <Panel position="bottom-left" className="omf-actions">
              <Button
                size="sm"
                variant="ghost"
                onClick={() =>
                  remove(
                    [],
                    links.filter((e) => e.selected),
                  )
                }
              >
                <Unplug />
                断开连线
              </Button>
            </Panel>
          )}
          {(notice || active) && (
            <div role="status" className="omf-notice">
              {notice || "请选择高亮端口或从组件库添加 · Esc 取消"}
            </div>
          )}
        </ReactFlow>
      </div>
    </div>
  );
}

export function Canvas(props: Props) {
  return (
    <ReactFlowProvider>
      <WorkArea {...props} />
    </ReactFlowProvider>
  );
}
