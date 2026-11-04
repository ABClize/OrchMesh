import { ArrowLeft, Maximize2, Minimize2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Empty,
  EmptyHeader,
  EmptyTitle,
  EmptyDescription,
} from "@/components/ui/empty";
import { useAuth } from "@/features/auth/useAuth";
import { useDetails, type DetailsTab } from "./detailsStore";
import { useConversationDetailsContext } from "./ConversationDetailsContext";
import { requestPreview } from "./detailsModel";
import { RequestProcess } from "./RequestProcess";
import { RequestFeedback } from "./RequestFeedback";
import { ConversationGantt, ConversationRelations } from "./ConversationCharts";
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
  const scoped = scopeGraph(graph.data, details.latestRoot?.id ?? null);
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
                <span>{call.parent_id ? "协作任务" : "最新请求"}</span>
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
                        ["queued", "running", "waiting"].includes(call.status)
                          ? "正在查找所选工具记录…"
                          : "暂时找不到这次工具调用的执行记录。"}
                      </p>
                    )}
                    <RequestProcess
                      key={`process-${call.id}`}
                      call={call}
                      calls={scoped.calls}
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
                    <EffectivePrompt
                      taskId={call.id}
                      status={call.status}
                      revision={call.revision}
                    />
                  ) : (
                    <p className="text-sm text-muted-foreground">
                      仅管理员可查看提示词。
                    </p>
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
