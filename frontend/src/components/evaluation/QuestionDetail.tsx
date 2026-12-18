import { clsx } from "clsx";
import { ArrowDown, ArrowUp, Check, Minus, X } from "lucide-react";
import { useState } from "react";

import type { AnswerEntry, RetrievalEntry, RetrievalQuestion } from "../../api/evaluation";
import { formatMs } from "../../lib/format";
import { pct } from "../../lib/evaluation";
import { Badge } from "../ui";

function Movement({ from, to }: { from: number | null; to: number }) {
  if (from === null) return null;
  if (from === to)
    return (
      <span className="inline-flex items-center text-zinc-400" title="Same rank before reranking">
        <Minus className="size-3" aria-hidden />
        <span className="sr-only">unchanged</span>
      </span>
    );
  const up = to < from;
  return (
    <span
      className={clsx("inline-flex items-center text-[11px]", up ? "text-emerald-700" : "text-zinc-500")}
      title={`Rank ${from} before reranking`}
    >
      {up ? <ArrowUp className="size-3" aria-hidden /> : <ArrowDown className="size-3" aria-hidden />}
      {`was ${from}`}
    </span>
  );
}

/** An answerable question whose first result is not relevant. */
function isMiss(q: RetrievalQuestion): boolean {
  return q.answerable && q.ranking[0]?.relevant !== true;
}

/** Per-question retrieval: each question's ranking, with relevance and the pre-rerank rank. */
export function RetrievalQuestions({ entries }: { entries: RetrievalEntry[] }) {
  const [label, setLabel] = useState(entries[0]?.label ?? "");
  const [open, setOpen] = useState<string | null>(null);
  const [onlyMisses, setOnlyMisses] = useState(false);
  const entry = entries.find((e) => e.label === label) ?? entries[0];
  if (!entry) return null;
  const misses = entry.questions.filter(isMiss);
  const shown = onlyMisses ? misses : entry.questions;
  return (
    <section aria-labelledby="retrieval-questions" className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <h3 id="retrieval-questions" className="mr-auto font-semibold text-zinc-900">
          Retrieval by question
        </h3>
        <label className="flex items-center gap-1.5 text-[12px] text-zinc-600">
          <input
            type="checkbox"
            checked={onlyMisses}
            onChange={(event) => {
              setOnlyMisses(event.target.checked);
            }}
          />
          Only misses ({misses.length})
        </label>
        <label className="flex items-center gap-1.5 text-[12px] text-zinc-600">
          Variant
          <select
            value={entry.label}
            onChange={(event) => {
              setLabel(event.target.value);
            }}
            className="h-7 max-w-72 rounded-md border border-zinc-200 bg-white px-1.5 text-[12.5px] text-zinc-900"
          >
            {entries.map((e) => (
              <option key={e.label} value={e.label}>
                {e.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 bg-white">
        {shown.length === 0 && (
          <li className="px-3 py-2 text-[13px] text-zinc-500">
            Every answerable question has a relevant chunk first.
          </li>
        )}
        {shown.map((q) => {
          const firstRelevant = q.ranking.find((h) => h.relevant)?.rank;
          const expanded = open === q.question_id;
          return (
            <li key={q.question_id}>
              <button
                type="button"
                aria-expanded={expanded}
                onClick={() => {
                  setOpen(expanded ? null : q.question_id);
                }}
                className="flex w-full items-start gap-3 px-3 py-2 text-left hover:bg-zinc-50"
              >
                <span className="w-10 shrink-0 text-[12px] text-zinc-400">{q.question_id}</span>
                <span className="min-w-0 flex-1 text-[13px] text-zinc-800">
                  {q.question ?? q.tags.join(", ")}
                  <span className="mt-0.5 flex flex-wrap gap-1">
                    {q.tags.map((t) => (
                      <Badge key={t}>{t}</Badge>
                    ))}
                  </span>
                </span>
                <span className="shrink-0 text-right text-[12px] text-zinc-600 tabular-nums">
                  {!q.answerable ? (
                    <Badge tone="amber">unanswerable</Badge>
                  ) : firstRelevant ? (
                    `first relevant at ${firstRelevant}`
                  ) : (
                    <Badge tone="red">not found</Badge>
                  )}
                  <span className="block text-zinc-400">{formatMs(q.latency_ms)}</span>
                </span>
              </button>
              {expanded && (
                <div className="border-t border-zinc-100 bg-zinc-50/60 px-3 py-2">
                  {q.answerable && (
                    <p className="mb-2 text-[12px] text-zinc-600">
                      Recall@5 {pct(q.metrics["recall@5"])} · MRR {(q.metrics.mrr ?? 0).toFixed(2)}
                      {q.top_rerank_score != null && ` · top rerank score ${q.top_rerank_score.toFixed(4)}`}
                    </p>
                  )}
                  <ol className="space-y-1 text-[12.5px]">
                    {q.ranking.map((hit) => (
                      <li key={hit.rank} className="flex items-start gap-2">
                        <span className="w-5 shrink-0 text-right text-zinc-500 tabular-nums">{hit.rank}</span>
                        {hit.relevant ? (
                          <Check
                            className="mt-0.5 size-3.5 shrink-0 text-emerald-700"
                            aria-label="relevant"
                          />
                        ) : (
                          <X className="mt-0.5 size-3.5 shrink-0 text-zinc-300" aria-label="not relevant" />
                        )}
                        <span className="min-w-0 flex-1 text-zinc-700">
                          <span className="font-medium text-zinc-900">{hit.file}</span>
                          {hit.section && <span className="text-zinc-500"> · {hit.section}</span>}
                          {hit.pages[0] != null && (
                            <span className="text-zinc-500">
                              {" "}
                              · p.{hit.pages[0]}
                              {hit.pages[1] != null && hit.pages[1] !== hit.pages[0]
                                ? `–${hit.pages[1]}`
                                : ""}
                            </span>
                          )}
                        </span>
                        {entry.variant.rerank && <Movement from={hit.pre_rerank_rank} to={hit.rank} />}
                        <span className="w-16 shrink-0 text-right text-zinc-500 tabular-nums">
                          {hit.score.toFixed(4)}
                        </span>
                      </li>
                    ))}
                  </ol>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

const STATUS_TONE = { answered: "green", refused: "amber", failed: "red" } as const;

/** Per-question answers: the answer against the expected one, with its checks. */
export function AnswerQuestions({ entries }: { entries: AnswerEntry[] }) {
  const [name, setName] = useState(entries[0]?.name ?? "");
  const [open, setOpen] = useState<string | null>(null);
  const entry = entries.find((e) => e.name === name) ?? entries[0];
  if (!entry) return null;
  return (
    <section aria-labelledby="answer-questions" className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <h3 id="answer-questions" className="mr-auto font-semibold text-zinc-900">
          Answers by question
        </h3>
        {entries.length > 1 && (
          <label className="flex items-center gap-1.5 text-[12px] text-zinc-600">
            Variant
            <select
              value={entry.name}
              onChange={(event) => {
                setName(event.target.value);
              }}
              className="h-7 rounded-md border border-zinc-200 bg-white px-1.5 text-[12.5px] text-zinc-900"
            >
              {entries.map((e) => (
                <option key={e.name} value={e.name}>
                  {e.name}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <ul className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 bg-white">
        {entry.questions.map((q) => {
          const expanded = open === q.id;
          const verdict =
            q.correct === true
              ? "correct"
              : q.correct === false
                ? "incorrect"
                : q.correct_refusal_decision
                  ? "right call"
                  : "wrong call";
          return (
            <li key={q.id}>
              <button
                type="button"
                aria-expanded={expanded}
                onClick={() => {
                  setOpen(expanded ? null : q.id);
                }}
                className="flex w-full items-start gap-3 px-3 py-2 text-left hover:bg-zinc-50"
              >
                <span className="w-10 shrink-0 text-[12px] text-zinc-400">{q.id}</span>
                <span className="min-w-0 flex-1 text-[13px] text-zinc-800">{q.question}</span>
                <span className="flex shrink-0 items-center gap-1.5">
                  <Badge tone={STATUS_TONE[q.status]}>{q.status}</Badge>
                  <Badge tone={verdict === "correct" || verdict === "right call" ? "green" : "red"}>
                    {verdict}
                  </Badge>
                </span>
              </button>
              {expanded && (
                <div className="space-y-2 border-t border-zinc-100 bg-zinc-50/60 px-3 py-2 text-[12.5px]">
                  <div>
                    <p className="text-[11px] font-medium text-zinc-500 uppercase">Expected</p>
                    <p className="text-zinc-700">
                      {q.expected_answer ?? "A refusal: the documents do not say."}
                    </p>
                  </div>
                  <div>
                    <p className="text-[11px] font-medium text-zinc-500 uppercase">Answer</p>
                    <p className="whitespace-pre-wrap text-zinc-900">{q.answer || q.error || "–"}</p>
                  </div>
                  <p className="text-zinc-600 tabular-nums">
                    {[
                      q.key_fact_recall != null && `key facts ${pct(q.key_fact_recall)}`,
                      q.citation_precision != null && `citation precision ${pct(q.citation_precision)}`,
                      q.grounding && `grounding: ${q.grounding}`,
                      q.verification && `verification: ${q.verification}`,
                      q.refusal_reason && `refusal: ${q.refusal_reason}`,
                      q.unsupported_numbers.length > 0 &&
                        `unsupported numbers: ${q.unsupported_numbers.join(", ")}`,
                      q.timings_ms.total != null && `total ${formatMs(q.timings_ms.total)}`,
                      q.timings_ms.time_to_first_token != null &&
                        `first token ${formatMs(q.timings_ms.time_to_first_token)}`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
