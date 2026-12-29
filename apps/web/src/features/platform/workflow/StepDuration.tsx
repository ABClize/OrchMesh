import type { components } from "@/lib/api-schema";
import { durationLabel } from "@/components/trace-waterfall/TraceWaterfall";

type Step = components["schemas"]["WorkflowStep"];

export function StepDuration({ step }: { step: Step }) {
  if (!step.started_at || !step.finished_at) return null;
  const ms = Date.parse(step.finished_at) - Date.parse(step.started_at);
  if (!Number.isFinite(ms) || ms < 0) return null;
  return (
    <time
      className="shrink-0 text-xs"
      dateTime={"PT" + ms / 1000 + "S"}
      title={"耗时（含等待） " + ms + " ms"}
    >
      {durationLabel(ms)}
    </time>
  );
}
