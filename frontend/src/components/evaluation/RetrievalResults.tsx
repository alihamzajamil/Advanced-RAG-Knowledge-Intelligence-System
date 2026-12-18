import { clsx } from "clsx";
import { useState } from "react";

import type { RetrievalEntry } from "../../api/evaluation";
import { formatMs } from "../../lib/format";
import { indexLabel, methodLabel, metricHelp, metricKs, num, pct, pivot } from "../../lib/evaluation";
import { BarList } from "../charts/BarList";

const METRICS = ["recall", "hit", "mrr", "ndcg", "precision", "page_recall", "document_recall"] as const;
const METRIC_NAMES: Record<(typeof METRICS)[number], string> = {
  recall: "Recall",
  hit: "Hit rate",
  mrr: "MRR",
  ndcg: "nDCG",
  precision: "Precision",
  page_recall: "Page recall",
  document_recall: "Document recall",
};

function metricKey(metric: string, k: number): string {
  return metric === "mrr" ? "mrr" : `${metric}@${k}`;
}

function Select({
  id,
  label,
  value,
  onChange,
  options,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { value: string; label: string }[];
}) {
  return (
    <label htmlFor={id} className="flex items-center gap-1.5 text-[12px] text-zinc-600">
      {label}
      <select
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
        className="h-7 rounded-md border border-zinc-200 bg-white px-1.5 text-[12.5px] text-zinc-900"
      >
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </label>
  );
}

/**
 * Retrieval results: one metric across index setups (chunking, headers, embedding model) ×
 * retrieval methods, what reranking changed, latency, and the evidence-gate calibration.
 */
export function RetrievalResults({ entries }: { entries: RetrievalEntry[] }) {
  const ks = metricKs(entries);
  const [metric, setMetric] = useState<string>("recall");
  const [k, setK] = useState<number>(ks.includes(5) ? 5 : (ks[ks.length - 1] ?? 5));
  const key = metricKey(metric, k);
  const table = pivot(entries);
  const values = entries.map((e) => e.summary.metrics[key]).filter((v): v is number => v !== undefined);
  const top = values.length ? Math.max(...values) : null;
  const questions = entries[0]?.summary.questions ?? 0;

  // Reranking's effect: each reranked variant against the same setup without it.
  const pairs = entries
    .filter((e) => e.variant.rerank)
    .map((after) => ({
      after,
      before: entries.find(
        (e) =>
          !e.variant.rerank && e.variant.mode === after.variant.mode && indexLabel(e) === indexLabel(after),
      ),
    }))
    .filter((p): p is { after: RetrievalEntry; before: RetrievalEntry } => p.before !== undefined);

  const calibrated = entries.filter((e) => e.threshold_calibration?.length);
  const [calibrationLabel, setCalibrationLabel] = useState(calibrated[0]?.label ?? "");
  const calibration = calibrated.find((e) => e.label === calibrationLabel) ?? calibrated[0];

  return (
    <div className="space-y-6">
      <section aria-labelledby="comparison">
        <div className="mb-2 flex flex-wrap items-center gap-3">
          <h3 id="comparison" className="mr-auto font-semibold text-zinc-900">
            Strategy comparison
          </h3>
          <Select
            id="metric"
            label="Metric"
            value={metric}
            onChange={setMetric}
            options={METRICS.map((m) => ({ value: m, label: METRIC_NAMES[m] }))}
          />
          {metric !== "mrr" && (
            <Select
              id="k"
              label="at k ="
              value={String(k)}
              onChange={(v) => {
                setK(Number(v));
              }}
              options={ks.map((v) => ({ value: String(v), label: String(v) }))}
            />
          )}
        </div>
        <p className="mb-2 text-[12px] text-zinc-500">
          {metricHelp(key)}, over {questions} answerable questions. Rows are index setups (chunking,
          contextual headers, embedding model); columns are retrieval methods. The best value is in bold.
        </p>
        <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
          <table className="w-full text-[12.5px]">
            <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
              <tr>
                <th className="px-3 py-2 text-left font-medium">Index</th>
                {table.columns.map((c) => (
                  <th key={c} className="px-3 py-2 text-right font-medium whitespace-nowrap">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100 tabular-nums">
              {table.rows.map((row) => (
                <tr key={row}>
                  <th scope="row" className="px-3 py-2 text-left font-normal whitespace-nowrap text-zinc-700">
                    {row}
                  </th>
                  {table.columns.map((column) => {
                    const value = table.cell(row, column)?.summary.metrics[key];
                    const isTop = value !== undefined && value === top;
                    return (
                      <td
                        key={column}
                        className={clsx(
                          "px-3 py-2 text-right",
                          isTop ? "font-semibold text-zinc-900" : "text-zinc-600",
                        )}
                      >
                        {metric === "mrr" || metric === "ndcg" ? num(value) : pct(value, 1)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {pairs.length > 0 && (
        <section aria-labelledby="rerank-effect">
          <h3 id="rerank-effect" className="mb-1 font-semibold text-zinc-900">
            Before and after reranking
          </h3>
          <p className="mb-2 text-[12px] text-zinc-500">
            The same candidates, re-ordered by the cross-encoder. Change in {metric === "mrr" ? "MRR" : key}{" "}
            and in median search latency.
          </p>
          <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
            <table className="w-full text-[12.5px] tabular-nums">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Setup</th>
                  <th className="px-3 py-2 text-right font-medium">Before</th>
                  <th className="px-3 py-2 text-right font-medium">After</th>
                  <th className="px-3 py-2 text-right font-medium">Change</th>
                  <th className="px-3 py-2 text-right font-medium">Latency p50</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {pairs.map(({ before, after }) => {
                  const b = before.summary.metrics[key];
                  const a = after.summary.metrics[key];
                  const delta = a !== undefined && b !== undefined ? a - b : null;
                  const asScore = metric === "mrr" || metric === "ndcg";
                  return (
                    <tr key={after.label}>
                      <th
                        scope="row"
                        className="px-3 py-2 text-left font-normal whitespace-nowrap text-zinc-700"
                      >
                        {indexLabel(after)} · {methodLabel(before)}
                      </th>
                      <td className="px-3 py-2 text-right text-zinc-600">{asScore ? num(b) : pct(b, 1)}</td>
                      <td className="px-3 py-2 text-right text-zinc-900">{asScore ? num(a) : pct(a, 1)}</td>
                      <td
                        className={clsx(
                          "px-3 py-2 text-right font-medium",
                          delta === null || Math.abs(delta) < 1e-9
                            ? "text-zinc-500"
                            : delta > 0
                              ? "text-emerald-700"
                              : "text-red-700",
                        )}
                      >
                        {delta === null
                          ? "–"
                          : Math.abs(delta) < 1e-9
                            ? "no change"
                            : `${delta > 0 ? "▲ +" : "▼ −"}${asScore ? Math.abs(delta).toFixed(3) : `${(Math.abs(delta) * 100).toFixed(1)} pts`}`}
                      </td>
                      <td className="px-3 py-2 text-right text-zinc-600">
                        {formatMs(before.summary.latency_ms.p50)} → {formatMs(after.summary.latency_ms.p50)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section aria-labelledby="latency" className="max-w-3xl">
        <h3 id="latency" className="mb-1 font-semibold text-zinc-900">
          Search latency (p50)
        </h3>
        <p className="mb-2 text-[12px] text-zinc-500">
          Per question, after indexing. Hover a bar for p95, chunk count and indexing time.
        </p>
        <BarList
          caption="Median search latency per variant"
          format={formatMs}
          rows={entries.map((e) => ({
            key: e.label,
            label: e.label,
            value: e.summary.latency_ms.p50,
            hint: `p95 ${formatMs(e.summary.latency_ms.p95)} · ${e.chunks} chunks, indexed in ${formatMs(e.indexing_ms)}`,
          }))}
        />
      </section>

      {calibration?.threshold_calibration && (
        <section aria-labelledby="calibration" className="max-w-3xl">
          <div className="mb-1 flex flex-wrap items-center gap-3">
            <h3 id="calibration" className="mr-auto font-semibold text-zinc-900">
              Evidence-gate calibration
            </h3>
            {calibrated.length > 1 && (
              <Select
                id="calibration-variant"
                label="Variant"
                value={calibration.label}
                onChange={setCalibrationLabel}
                options={calibrated.map((e) => ({ value: e.label, label: e.label }))}
              />
            )}
          </div>
          <p className="mb-2 text-[12px] text-zinc-500">
            How a minimum rerank score would treat each question: answerable questions should pass,
            unanswerable ones should be blocked before reaching the model.
          </p>
          <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
            <table className="w-full text-[12.5px] tabular-nums">
              <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Threshold</th>
                  <th className="px-3 py-2 text-right font-medium">Answerable passed</th>
                  <th className="px-3 py-2 text-right font-medium">Unanswerable blocked</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-100">
                {calibration.threshold_calibration.map((row) => (
                  <tr key={row.threshold}>
                    <td className="px-3 py-1.5 text-zinc-700">{row.threshold}</td>
                    <td className="px-3 py-1.5 text-right text-zinc-700">
                      {row.answerable_passed}/{row.answerable_total}
                    </td>
                    <td className="px-3 py-1.5 text-right text-zinc-700">
                      {row.unanswerable_blocked}/{row.unanswerable_total}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
