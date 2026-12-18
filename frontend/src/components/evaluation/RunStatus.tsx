import { type EvaluationSummary, progressOf } from "../../api/evaluation";
import { Badge, type Tone } from "../ui";

const TONES: Record<string, Tone> = {
  queued: "neutral",
  running: "blue",
  completed: "green",
  failed: "red",
  cancelled: "amber",
};

export function RunStatusBadge({ status }: { status: string }) {
  return <Badge tone={TONES[status] ?? "neutral"}>{status.charAt(0).toUpperCase() + status.slice(1)}</Badge>;
}

export function RunProgress({ run }: { run: EvaluationSummary }) {
  const progress = progressOf(run);
  if (run.status !== "running" || !progress) return null;
  const share = progress.total ? progress.done / progress.total : 0;
  return (
    <div className="mt-1 max-w-64">
      <div
        className="h-1.5 overflow-hidden rounded-full bg-sky-100"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={progress.total}
        aria-valuenow={progress.done}
        aria-label={progress.stage}
      >
        <div
          className="h-full rounded-full bg-sky-600 transition-[width]"
          style={{ width: `${share * 100}%` }}
        />
      </div>
      <p className="mt-0.5 truncate text-[11px] text-zinc-500" title={progress.stage}>
        {progress.stage} · {progress.done}/{progress.total}
      </p>
    </div>
  );
}
