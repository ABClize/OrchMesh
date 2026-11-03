import { useState } from "react";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Maximize2,
  Minimize2,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";
import { useAuth } from "@/features/auth/useAuth";
import { useDetails, type DetailsTab } from "./detailsStore";
import { useConversationDetailsContext } from "./ConversationDetailsContext";
import { nativeRecordId, requestLabel, requestPreview } from "./detailsModel";
import { RequestProcess } from "./RequestProcess";
import { RequestFeedback } from "./RequestFeedback";
import { CollaborationTrace } from "./CollaborationTrace";
import { AgentRelations } from "./AgentRelations";
import { EffectivePrompt } from "./EffectivePrompt";
import { ObservationStatus } from "./ObservationStatus";
import { FeedNotice, LoadingObservation } from "./Feedback";
import { formatTime, scopeGraph } from "./model";
import "./observation.css";

export function ConversationDetails({
  conversationId,
  readOnly = false,
}: {
  conversationId: string;
  readOnly?: boolean;
}) {
  const details = useConversationDetailsContext(conversationId);
  const { me } = useAuth();
  const close = useDetails((state) => state.close);
  const expanded = useDetails((state) => state.expanded);
  const setExpanded = useDetails((state) => state.setExpanded);
  const { call, graph, history } = details;
  const [relation, setRelation] = useState<{
    kind: "node" | "edge";
    id: string;
  } | null>(null);
  const childCalls = graph.data.calls
    .filter((call) => call.parent_id)
    .toSorted(
      (a, b) =>
        a.created_at.localeCompare(b.created_at) || a.id.localeCompare(b.id),
    );
  const position = call?.parent_id
    ? -1
    : details.roots.findIndex((item) => item.id === call?.id);
  const scoped = call ? scopeGraph(graph.data, call.root_id) : graph.data;
  const associated =
    relation?.kind === "node"
      ? scoped.nodes.find((node) => node.id === relation.id)
      : scoped.edges.find((edge) => edge.id === relation?.id);
  return (
    <section
      id="conversation-details"
      className="conversation-details"
      aria-label="详情"
    >
      <header className="conversation-details-header">
        <h2>详情</h2>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon-sm"
            className="hidden md:inline-flex"
            aria-label={expanded ? "收起详情面板" : "展开详情面板"}
            onClick={() => setExpanded(!expanded)}
          >
            {expanded ? <Minimize2 /> : <Maximize2 />}
          </Button>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label="关闭详情"
            onClick={close}
          >
            <X />
          </Button>
        </div>
      </header>
      <FeedNotice {...graph} />
      {!graph.data.calls.length ? (
        <div className="conversation-details-body">
          {graph.connection === "connecting" ? (
            <LoadingObservation />
          ) : (
            <Empty>
              <EmptyHeader>
                <EmptyTitle>尚无执行记录</EmptyTitle>
                <EmptyDescription>
                  发送消息后，可以查看对应请求的执行详情。
                </EmptyDescription>
              </EmptyHeader>
            </Empty>
          )}
        </div>
      ) : (
        <>
          <div className="conversation-details-request">
            <div className="conversation-details-selector">
              <Select
                value={details.taskId ?? ""}
                onValueChange={(id) => details.chooseTask(id)}
              >
                <SelectTrigger aria-label="当前请求" className="min-w-0 flex-1">
                  <SelectValue placeholder="选择请求" />
                </SelectTrigger>
                <SelectContent position="popper">
                  <SelectGroup>
                    <SelectLabel>请求记录</SelectLabel>
                    {details.roots.map((item) => (
                      <SelectItem key={item.id} value={item.id}>
                        {requestLabel(item, details.metadata)} ·{" "}
                        {requestPreview(item)}
                      </SelectItem>
                    ))}
                  </SelectGroup>
                  {!!childCalls.length && (
                    <SelectGroup>
                      <SelectLabel>协作任务</SelectLabel>
                      {childCalls.map((item) => (
                        <SelectItem key={item.id} value={item.id}>
                          {item.name} · {requestPreview(item)}
                        </SelectItem>
                      ))}
                    </SelectGroup>
                  )}
                </SelectContent>
              </Select>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="上一个请求"
                disabled={position <= 0}
                onClick={() =>
                  details.chooseTask(details.roots[position - 1].id)
                }
              >
                <ChevronLeft />
              </Button>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="下一个请求"
                disabled={position < 0 || position >= details.roots.length - 1}
                onClick={() =>
                  details.chooseTask(details.roots[position + 1].id)
                }
              >
                <ChevronRight />
              </Button>
            </div>
            {call && (
              <div className="conversation-details-meta">
                <ObservationStatus activity={call.activity} />
                <span>
                  {call.name} · {formatTime(call.created_at)}
                </span>
                {readOnly && <span>只读</span>}
              </div>
            )}
            {call?.parent_id && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => details.chooseTask(call.parent_id!, true)}
              >
                <ArrowLeft data-icon="inline-start" />
                返回上级请求
              </Button>
            )}
          </div>
          {!call ? (
            <div className="conversation-details-body">
              {details.taskId ? (
                <Empty>
                  <EmptyHeader>
                    <EmptyTitle>所选请求不在当前对话中</EmptyTitle>
                  </EmptyHeader>
                </Empty>
              ) : (
                <LoadingObservation />
              )}
            </div>
          ) : (
            <Tabs
              value={details.tab}
              onValueChange={(tab) => details.changeTab(tab as DetailsTab)}
              className="conversation-details-tabs"
            >
              <TabsList variant="line" aria-label="详情视图">
                <TabsTrigger value="process">执行过程</TabsTrigger>
                <TabsTrigger value="prompt">提示词</TabsTrigger>
                <TabsTrigger value="waterfall">甘特图</TabsTrigger>
                <TabsTrigger value="relations">协作关系</TabsTrigger>
              </TabsList>
              <div
                role="region"
                aria-label="详情内容"
                tabIndex={0}
                className="conversation-details-body"
              >
                <TabsContent value="process">
                  <div className="conversation-details-process">
                    <RequestFeedback
                      key={`feedback-${call.id}`}
                      call={call}
                      calls={graph.data.calls}
                      readOnly={readOnly}
                      onSelectTask={(id) => details.chooseTask(id, true)}
                    />
                    {details.toolTarget && (
                      <p
                        role="status"
                        className="text-sm text-muted-foreground"
                      >
                        {!history.data ||
                        history.loading ||
                        history.hasMore ||
                        ["queued", "running", "waiting"].includes(call.status)
                          ? "正在查找所选工具记录…"
                          : "暂时找不到这次工具调用的执行记录。"}
                      </p>
                    )}
                    <RequestProcess
                      key={`process-${call.id}`}
                      call={call}
                      calls={graph.data.calls}
                      history={history}
                      selectedRecordId={details.selectedRecordId}
                      onSelectRecord={details.selectRecord}
                      onSelectTask={(id) => details.chooseTask(id, true)}
                      navigationVersion={details.navigationVersion}
                    />
                  </div>
                </TabsContent>
                <TabsContent value="prompt">
                  {me.data?.is_superuser ? (
                    <EffectivePrompt taskId={call.id} />
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      仅管理员可查看提示词。
                    </p>
                  )}
                </TabsContent>
                <TabsContent value="waterfall">
                  <CollaborationTrace
                    key={call.root_id}
                    calls={scoped.calls}
                    live={graph.connection === "live"}
                    selectedId={call.id}
                    onSelect={(span) => {
                      const target = graph.data.calls.find(
                        (item) => item.id === span.taskId,
                      );
                      if (!target) return;
                      if (span.record)
                        details.jumpToRecord(
                          target.id,
                          nativeRecordId(target, span.record.events[0].seq),
                        );
                      else details.chooseTask(target.id);
                    }}
                  />
                </TabsContent>
                <TabsContent value="relations">
                  <AgentRelations
                    graph={scoped}
                    selected={relation?.id ?? null}
                    onSelect={(kind, id) =>
                      setRelation(relation?.id === id ? null : { kind, id })
                    }
                  />
                  {associated && (
                    <div className="session-related-tasks">
                      {scoped.calls
                        .filter((item) => associated.task_ids.includes(item.id))
                        .map((item) => (
                          <Button
                            key={item.id}
                            variant="outline"
                            onClick={() => details.chooseTask(item.id, true)}
                          >
                            {requestLabel(item, details.metadata)} ·{" "}
                            {requestPreview(item)}
                          </Button>
                        ))}
                    </div>
                  )}
                </TabsContent>
              </div>
            </Tabs>
          )}
        </>
      )}
    </section>
  );
}
