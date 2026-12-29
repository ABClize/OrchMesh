import {
  Activity,
  List,
  FileText,
  ChartGantt,
  Network,
  Maximize2,
  Minimize2,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";
import { useDetails, type DetailsTab } from "./detailsStore";
import { useConversationDetailsContext } from "./ConversationDetailsContext";
import { requestPreview } from "./detailsModel";
import { RequestProcess } from "./RequestProcess";
import { RequestFeedback } from "./RequestFeedback";
import { StopBranch } from "./StopBranch";
import { ConversationGantt, ConversationRelations } from "./ConversationCharts";
import { EffectivePrompt } from "./EffectivePrompt";
import { AgentViewControl } from "./AgentViewControl";
import { ObservationStatus } from "./ObservationStatus";
import { FeedNotice, LoadingObservation } from "./Feedback";
import {
  isActive,
  isForeground,
  taskLabel,
  formatTime,
  scopeGraph,
} from "./model";
import "./observation.css";

export function ConversationDetails({
  conversationId,
  readOnly = false,
}: {
  conversationId: string;
  readOnly?: boolean;
}) {
  const details = useConversationDetailsContext(conversationId);
  const close = useDetails((state) => state.close);
  const expanded = useDetails((state) => state.expanded);
  const setExpanded = useDetails((state) => state.setExpanded);
  const { call, graph, history } = details;
  const scoped = scopeGraph(graph.data, details.latestRoot?.id ?? null);
  return (
    <section
      id="conversation-details"
      className="conversation-details"
      aria-label="详情"
    >
      <header className="conversation-details-header">
        <h2>
          <Activity size={18} className="text-primary" aria-hidden />
          详情
        </h2>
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
      {details.orderError && (
        <Alert variant="destructive">
          <AlertDescription>
            无法确认最新请求：{details.orderError}
          </AlertDescription>
          <Button variant="outline" onClick={details.retryOrder}>
            重新读取最新请求
          </Button>
        </Alert>
      )}
      {!details.roots.length ? (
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
            {call && (
              <div
                role="group"
                aria-label="当前请求"
                className="conversation-details-summary"
              >
                <span>
                  {call.workflow_id ? "后台工作流" : taskLabel[call.kind]}
                </span>
                <p className="truncate" title={call.prompt}>
                  {requestPreview(call)}
                </p>
              </div>
            )}
            {call && (
              <div className="conversation-details-meta">
                <ObservationStatus activity={call.activity} />
                <span>
                  {call.name} · {formatTime(call.created_at)}
                </span>
                {readOnly && <span>只读</span>}
                {!readOnly &&
                  !isForeground(call) &&
                  graph.connection === "live" &&
                  isActive(call.status) &&
                  call.status !== "cancelling" && (
                    <StopBranch
                      key={call.id}
                      call={call}
                      calls={scoped.calls}
                    />
                  )}
              </div>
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
              ) : !details.orderError ? (
                <LoadingObservation />
              ) : null}
            </div>
          ) : (
            <Tabs
              value={details.tab}
              onValueChange={(tab) => details.changeTab(tab as DetailsTab)}
              className="conversation-details-tabs"
            >
              <TabsList variant="line" aria-label="详情视图">
                <TabsTrigger value="process">
                  <List size={15} aria-hidden />
                  执行过程
                </TabsTrigger>
                <TabsTrigger value="prompt">
                  <FileText size={15} aria-hidden />
                  提示词
                </TabsTrigger>
                <TabsTrigger value="waterfall">
                  <ChartGantt size={15} aria-hidden />
                  甘特图
                </TabsTrigger>
                <TabsTrigger value="relations">
                  <Network size={15} aria-hidden />
                  协作关系
                </TabsTrigger>
              </TabsList>
              <div
                role="region"
                aria-label="详情内容"
                tabIndex={0}
                className="conversation-details-body"
              >
                {["process", "prompt"].includes(details.tab) && (
                  <AgentViewControl
                    graph={scoped}
                    taskId={call.id}
                    onSelect={details.chooseTask}
                  />
                )}
                <TabsContent value="process">
                  <div className="conversation-details-process">
                    <RequestFeedback
                      key={`feedback-${call.id}`}
                      call={call}
                      calls={scoped.calls}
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
                        isActive(call.status)
                          ? "正在查找所选工具记录…"
                          : "暂时找不到这次工具调用的执行记录。"}
                      </p>
                    )}
                    {!call.workflow_id && (
                      <RequestProcess
                        key={`process-${call.root_id}`}
                        call={call}
                        calls={scoped.calls}
                        history={history}
                        selectedRecordId={details.selectedRecordId}
                        onSelectRecord={details.selectRecord}
                        onJump={(id) => details.jumpToRecord(call.id, id)}
                        onSelectTask={(id) => details.chooseTask(id, true)}
                        navigationVersion={details.navigationVersion}
                      />
                    )}
                  </div>
                </TabsContent>
                <TabsContent value="prompt">
                  {call.workflow_id ? (
                    <p className="p-4 text-sm text-muted-foreground">
                      此工作流按固定规则执行。选择智能体子任务可查看其提示词。
                    </p>
                  ) : (
                    <EffectivePrompt
                      taskId={call.id}
                      status={call.status}
                      revision={call.revision}
                    />
                  )}
                </TabsContent>
                <TabsContent value="waterfall">
                  <ConversationGantt conversationId={conversationId} />
                </TabsContent>
                <TabsContent value="relations">
                  <ConversationRelations conversationId={conversationId} />
                </TabsContent>
              </div>
            </Tabs>
          )}
        </>
      )}
    </section>
  );
}
