import type { AnswerEntry } from "../../api/evaluation";
import { formatMs } from "../../lib/format";
import { num, pct } from "../../lib/evaluation";

type Row = { label: string; help: string; value: (e: AnswerEntry) => string };

const ROWS: Row[] = [
  {
    label: "Accuracy",
    help: "Answerable questions answered with every key fact",
    value: (e) => pct(e.summary.answerable.accuracy),
  },
  {
    label: "Key-fact recall",
    help: "Share of expected key facts in the answer",
    value: (e) => pct(e.summary.answerable.key_fact_recall),
  },
  {
    label: "Citation precision",
    help: "Cited sources that contain evidence",
    value: (e) => pct(e.summary.answerable.citation_precision),
  },
  {
    label: "Citation recall",
    help: "Evidence-bearing sources that were cited",
    value: (e) => pct(e.summary.answerable.citation_recall),
  },
  {
    label: "Context precision",
    help: "Sources given to the model that hold evidence",
    value: (e) => pct(e.summary.answerable.context_precision),
  },
  {
    label: "Context recall",
    help: "Evidence quotes present in the model's context",
    value: (e) => pct(e.summary.answerable.context_recall),
  },
  {
    label: "Answer relevance",
    help: "Embedding similarity between question and answer (a weak signal)",
    value: (e) => num(e.summary.answerable.answer_relevance),
  },
  {
    label: "False refusals",
    help: "Answerable questions the system declined",
    value: (e) => `${e.summary.answerable.false_refusals}/${e.summary.answerable.n}`,
  },
  {
    label: "Correct refusals",
    help: "Unanswerable questions the system declined",
    value: (e) => `${e.summary.unanswerable.refused}/${e.summary.unanswerable.n}`,
  },
  {
    label: "Refusal decisions",
    help: "Questions where answering or refusing was the right call",
    value: (e) => pct(e.summary.refusal_decision_accuracy),
  },
  {
    label: "Latency p50",
    help: "Whole answer, retrieval to last token",
    value: (e) => formatMs(e.summary.latency_ms.total_p50),
  },
  { label: "Latency p95", help: "Whole answer", value: (e) => formatMs(e.summary.latency_ms.total_p95) },
  {
    label: "First token p50",
    help: "Time until the first answer token",
    value: (e) => formatMs(e.summary.latency_ms.first_token_p50),
  },
  {
    label: "Prompt tokens (mean)",
    help: "Prompt size sent to the model",
    value: (e) =>
      e.summary.prompt_tokens_mean == null ? "–" : String(Math.round(e.summary.prompt_tokens_mean)),
  },
];

/** Generation metrics, one column per answer variant. */
export function AnswerResults({ entries }: { entries: AnswerEntry[] }) {
  const first = entries[0];
  return (
    <section aria-labelledby="answers" className="space-y-2">
      <h3 id="answers" className="font-semibold text-zinc-900">
        Generation metrics
      </h3>
      {first && (
        <p className="text-[12px] text-zinc-500">
          {first.llm_model ?? "Local model"} · {first.summary.answerable.n} answerable and{" "}
          {first.summary.unanswerable.n} unanswerable questions. Accuracy is a key-fact match, not a human
          judgement.
        </p>
      )}
      <div className="overflow-x-auto rounded-lg border border-zinc-200 bg-white">
        <table className="w-full text-[12.5px] tabular-nums">
          <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
            <tr>
              <th className="px-3 py-2 text-left font-medium">Metric</th>
              {entries.map((e) => (
                <th key={e.name} className="px-3 py-2 text-right font-medium whitespace-nowrap">
                  {e.name}
                  <span className="block text-[11px] font-normal text-zinc-400">{e.index}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-zinc-100">
            {ROWS.map((row) => (
              <tr key={row.label}>
                <th scope="row" className="px-3 py-1.5 text-left font-normal text-zinc-700" title={row.help}>
                  {row.label}
                  <span className="block text-[11px] text-zinc-400">{row.help}</span>
                </th>
                {entries.map((e) => (
                  <td key={e.name} className="px-3 py-1.5 text-right text-zinc-800">
                    {row.value(e)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
