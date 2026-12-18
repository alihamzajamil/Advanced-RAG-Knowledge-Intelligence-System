import { clsx } from "clsx";
import { Activity } from "lucide-react";
import { useState } from "react";

import { describeError } from "../api/client";
import {
  type Filters,
  TRACE_KINDS,
  type TraceKind,
  type TraceRead,
  useTraceSummary,
  useTraces,
} from "../api/observability";
import { useKnowledgeBases } from "../api/queries";
import { BarList } from "../components/charts/BarList";
import { ColumnChart } from "../components/charts/ColumnChart";
import { LineChart } from "../components/charts/LineChart";
import { Badge, EmptyState, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { formatMs, formatRelative } from "../lib/format";
import { STAGE_HELP, bucketLabel, stageName, stageRows } from "../lib/stages";

const WINDOWS = [
  { hours: 1, label: "Last hour" },
  { hours: 24, label: "Last 24 hours" },
  { hours: 24 * 7, label: "Last 7 days" },
  { hours: 24 * 30, label: "Last 30 days" },
];

const VALUE_NAMES: Record<string, string> = {
  prompt: "Prompt tokens",
  completion: "Completion tokens",
  cached: "Cached prompt tokens",
  prompt_per_s: "Prompt processing (tokens/s)",
  decode_per_s: "Generation speed (tokens/s)",
  retrieved_chunks: "Retrieved chunks",
  sources: "Sources given to the model",
  context_tokens: "Context tokens",
  chunks: "Chunks",
  pages: "Pages",
};

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white px-4 py-3">
      <p className="text-[12px] text-zinc-500">{label}</p>
      <p className="mt-1 text-xl font-semibold text-zinc-900">{value}</p>
      {note && <p className="mt-0.5 text-[11px] text-zinc-500">{note}</p>}
    </div>
  );
}

function Filter({
  id,
  label,
  ariaLabel,
  value,
  onChange,
  children,
}: {
  id: string;
  label: string;
  /** A fuller name where the visible label is ambiguous on the page. */
  ariaLabel?: string;
  value: string;
  onChange: (value: string) => void;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-[11px] font-medium text-zinc-500 uppercase">
        {label}
      </label>
      <select
        id={id}
        aria-label={ariaLabel}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
        className="h-8 rounded-md border border-zinc-200 bg-white px-2 text-[13px]"
      >
        {children}
      </select>
    </div>
  );
}

const STATUS_TONE: Record<string, "green" | "amber" | "red" | "neutral"> = {
  completed: "green",
  answered: "green",
  refused: "amber",
  cancelled: "amber",
  failed: "red",
};

function TraceRow({ trace }: { trace: TraceRead }) {
  const [open, setOpen] = useState(false);
  const attributes = trace.attributes as Record<string, unknown>;
  const title =
    typeof attributes.question === "string"
      ? attributes.question
      : typeof attributes.query === "string"
        ? attributes.query
        : typeof attributes.filename === "string"
          ? attributes.filename
          : (trace.subject_id ?? trace.id);
  const stages = Object.entries(trace.stages);
  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => {
          setOpen((v) => !v);
        }}
        className="flex w-full items-center gap-3 px-3 py-2 text-left hover:bg-zinc-50"
      >
        <span className="min-w-0 flex-1 truncate text-[13px] text-zinc-800">{title}</span>
        <Badge tone={STATUS_TONE[trace.status] ?? "neutral"}>{trace.status}</Badge>
        <span className="w-16 shrink-0 text-right text-[12px] text-zinc-700 tabular-nums">
          {formatMs(trace.total_ms)}
        </span>
        <span className="hidden w-24 shrink-0 text-right text-[12px] text-zinc-500 sm:block">
          {formatRelative(trace.created_at)}
        </span>
      </button>
      {open && (
        <div className="grid gap-4 border-t border-zinc-100 bg-zinc-50/60 px-3 py-3 lg:grid-cols-2">
          <div>
            <p className="mb-1 text-[11px] font-medium text-zinc-500 uppercase">Stages</p>
            {stages.length ? (
              <BarList
                caption="Stage durations"
                format={formatMs}
                max={trace.total_ms}
                rows={stages.map(([name, ms]) => ({
                  key: name,
                  label: name,
                  value: ms,
                  hint: STAGE_HELP[name],
                }))}
              />
            ) : (
              <p className="text-[12px] text-zinc-500">No stages recorded.</p>
            )}
            {trace.error && <p className="mt-2 text-[12px] text-red-700">{trace.error}</p>}
          </div>
          <div className="min-w-0">
            <p className="mb-1 text-[11px] font-medium text-zinc-500 uppercase">Attributes</p>
            <pre className="max-h-64 overflow-auto rounded border border-zinc-200 bg-white p-2 text-[11.5px] text-zinc-700">
              {JSON.stringify({ request_id: trace.request_id, ...attributes }, null, 2)}
            </pre>
          </div>
        </div>
      )}
    </li>
  );
}

export function PerformancePage() {
  const knowledgeBases = useKnowledgeBases();
  const [filters, setFilters] = useState<Filters>({
    kind: "conversation_turn",
    hours: 24,
    knowledgeBaseId: "",
  });
  const [status, setStatus] = useState("");
  const summary = useTraceSummary(filters);
  const traces = useTraces({ ...filters, status, limit: 50 });
  const data = summary.data;
  const points = data?.timeseries.points ?? [];
  const bucket = data?.timeseries.bucket_minutes ?? 60;
  const labels = points.map((p) => bucketLabel(p.start, bucket));
  const stages = data ? stageRows(data.stages_ms) : [];
  const values = data ? Object.entries(data.values) : [];
  // Bars share one scale: the largest p50 on screen. (A stage can exceed the overall p50 when
  // only some requests run it, e.g. reranking.)
  const barMax = Math.max(data?.total_ms.p50 ?? 0, ...stages.map((r) => r.dist.p50 ?? 0));
  const generates = filters.kind === "answer" || filters.kind === "conversation_turn";
  const completed = data
    ? data.count -
      Object.entries(data.statuses)
        .filter(([s]) => s === "failed" || s === "cancelled")
        .reduce((n, [, c]) => n + c, 0)
    : 0;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Performance"
        description="Latency and throughput from the traces the API records for every request. Refreshes every 15 seconds."
      />
      <div className="flex-1 space-y-6 overflow-y-auto px-4 py-6 md:px-8">
        <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Filters">
          <Filter
            id="window"
            label="Window"
            value={String(filters.hours)}
            onChange={(v) => {
              setFilters((f) => ({ ...f, hours: Number(v) }));
            }}
          >
            {WINDOWS.map((w) => (
              <option key={w.hours} value={w.hours}>
                {w.label}
              </option>
            ))}
          </Filter>
          <Filter
            id="kind"
            label="Request type"
            value={filters.kind}
            onChange={(v) => {
              setFilters((f) => ({ ...f, kind: v as TraceKind }));
            }}
          >
            {TRACE_KINDS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </Filter>
          <Filter
            id="kb-filter"
            label="Knowledge base"
            ariaLabel="Filter by knowledge base"
            value={filters.knowledgeBaseId}
            onChange={(v) => {
              setFilters((f) => ({ ...f, knowledgeBaseId: v }));
            }}
          >
            <option value="">All</option>
            {knowledgeBases.data?.map((kb) => (
              <option key={kb.id} value={kb.id}>
                {kb.name}
              </option>
            ))}
          </Filter>
          {summary.isFetching && <Spinner className="mb-2" />}
        </div>

        {summary.isError && <ErrorNote>{describeError(summary.error)}</ErrorNote>}
        {summary.isPending && <Spinner />}
        {data && data.count === 0 && (
          <EmptyState icon={<Activity className="size-6" />} title="No requests in this window">
            Ask a question, search or upload a document, then come back. Traces are kept for the configured
            retention period.
          </EmptyState>
        )}
        {data && data.count > 0 && (
          <div className={clsx("space-y-6 transition-opacity", summary.isPlaceholderData && "opacity-60")}>
            <div className={clsx("grid grid-cols-2 gap-3", generates ? "lg:grid-cols-5" : "lg:grid-cols-4")}>
              <Tile label="Requests" value={data.count.toLocaleString()} note={`${completed} completed`} />
              <Tile
                label="Error rate"
                value={data.error_rate == null ? "–" : `${(data.error_rate * 100).toFixed(1)}%`}
                note={Object.entries(data.statuses)
                  .map(([s, n]) => `${n} ${s}`)
                  .join(", ")}
              />
              <Tile
                label="Latency p50"
                value={formatMs(data.total_ms.p50)}
                note={`mean ${formatMs(data.total_ms.mean)}`}
              />
              <Tile
                label="Latency p95"
                value={formatMs(data.total_ms.p95)}
                note={`max ${formatMs(data.total_ms.max)}`}
              />
              {generates && (
                <Tile
                  label="Prompt cache hits"
                  value={
                    data.prompt_cache_hit_ratio == null
                      ? "–"
                      : `${(data.prompt_cache_hit_ratio * 100).toFixed(0)}%`
                  }
                  note="Prompt tokens served from llama.cpp's cache"
                />
              )}
            </div>

            <div className="grid gap-4 xl:grid-cols-2">
              <LineChart
                title="Latency"
                subtitle={`Completed requests, per ${bucket >= 60 ? `${bucket / 60} h` : `${bucket} min`}`}
                x={labels}
                series={[
                  { name: "p50", values: points.map((p) => p.p50_ms ?? null) },
                  { name: "p95", values: points.map((p) => p.p95_ms ?? null) },
                ]}
                format={formatMs}
              />
              <ColumnChart
                title="Requests"
                subtitle={`Per ${bucket >= 60 ? `${bucket / 60} h` : `${bucket} min`}`}
                x={labels}
                values={points.map((p) => p.count)}
                integer
                format={(v) => String(Math.round(v))}
                detail={(i) => {
                  const failed = points[i]?.failed ?? 0;
                  return failed ? `${failed} failed or cancelled` : null;
                }}
              />
            </div>

            <section aria-labelledby="stages" className="max-w-4xl">
              <h2 id="stages" className="mb-1 font-semibold text-zinc-900">
                Where the time goes
              </h2>
              <p className="mb-2 text-[12px] text-zinc-500">
                Per stage, over completed requests. Stages overlap (first token falls inside generation;
                sub-stages sit inside their parent), so they do not add up to the total. Bars compare p50s on
                one scale; n counts the requests that ran the stage.
              </p>
              <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
                <table className="w-full text-[12.5px] tabular-nums">
                  <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                    <tr>
                      <th className="px-3 py-2 text-left font-medium">Stage</th>
                      <th className="px-3 py-2 text-right font-medium">n</th>
                      <th className="px-3 py-2 text-right font-medium">p50</th>
                      <th className="px-3 py-2 text-right font-medium">p95</th>
                      <th className="px-3 py-2 text-right font-medium">max</th>
                      <th className="hidden w-1/3 px-3 py-2 md:table-cell">
                        <span className="sr-only">p50, relative to the slowest stage</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-100">
                    {stages.map((row) => {
                      const share = barMax ? (row.dist.p50 ?? 0) / barMax : 0;
                      return (
                        <tr key={row.name}>
                          <th
                            scope="row"
                            className={clsx(
                              "px-3 py-1.5 text-left font-normal",
                              row.depth ? "text-zinc-500" : "text-zinc-800",
                            )}
                            style={{ paddingLeft: 12 + row.depth * 16 }}
                            title={STAGE_HELP[row.name]}
                          >
                            {stageName(row.name)}
                          </th>
                          <td className="px-3 py-1.5 text-right text-zinc-500">{row.dist.count}</td>
                          <td className="px-3 py-1.5 text-right text-zinc-900">{formatMs(row.dist.p50)}</td>
                          <td className="px-3 py-1.5 text-right text-zinc-700">{formatMs(row.dist.p95)}</td>
                          <td className="px-3 py-1.5 text-right text-zinc-500">{formatMs(row.dist.max)}</td>
                          <td className="hidden px-3 py-1.5 md:table-cell">
                            <div
                              className="h-2 rounded-r-[4px] bg-[#257de0]"
                              style={{ width: `${Math.min(100, share * 100).toFixed(1)}%` }}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            {values.length > 0 && (
              <section aria-labelledby="sizes" className="max-w-4xl">
                <h2 id="sizes" className="mb-2 font-semibold text-zinc-900">
                  Tokens and throughput
                </h2>
                <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
                  <table className="w-full text-[12.5px] tabular-nums">
                    <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                      <tr>
                        <th className="px-3 py-2 text-left font-medium">Measure</th>
                        <th className="px-3 py-2 text-right font-medium">mean</th>
                        <th className="px-3 py-2 text-right font-medium">p50</th>
                        <th className="px-3 py-2 text-right font-medium">p95</th>
                        <th className="px-3 py-2 text-right font-medium">max</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-100">
                      {values.map(([name, dist]) => (
                        <tr key={name}>
                          <th scope="row" className="px-3 py-1.5 text-left font-normal text-zinc-800">
                            {VALUE_NAMES[name] ?? name}
                          </th>
                          {[dist.mean, dist.p50, dist.p95, dist.max].map((v, i) => (
                            <td key={i} className="px-3 py-1.5 text-right text-zinc-700">
                              {v == null ? "–" : Math.round(v).toLocaleString()}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </div>
        )}

        <section aria-labelledby="traces" className="max-w-5xl">
          <div className="mb-2 flex flex-wrap items-end gap-3">
            <h2 id="traces" className="mr-auto font-semibold text-zinc-900">
              Recent requests
            </h2>
            <Filter id="status" label="Status" value={status} onChange={setStatus}>
              <option value="">Any</option>
              {["completed", "answered", "refused", "failed", "cancelled"].map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </Filter>
          </div>
          {traces.isError && <ErrorNote>{describeError(traces.error)}</ErrorNote>}
          {traces.data && traces.data.items.length === 0 && (
            <p className="text-[13px] text-zinc-500">No matching requests.</p>
          )}
          {traces.data && traces.data.items.length > 0 && (
            <>
              <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 bg-white">
                {traces.data.items.map((trace) => (
                  <TraceRow key={trace.id} trace={trace} />
                ))}
              </ul>
              <p className="mt-1 text-[12px] text-zinc-500">
                Showing {traces.data.items.length} of {traces.data.total}, newest first.
              </p>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
