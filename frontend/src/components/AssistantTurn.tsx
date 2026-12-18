import { clsx } from "clsx";
import { AlertTriangle, CornerDownRight, Search, ShieldAlert, Square } from "lucide-react";

import type { Grounding, TurnResponse } from "../api/types";
import { formatMs } from "../lib/format";
import { refusalText, type TurnView } from "../lib/turns";
import { AnswerText } from "./AnswerText";
import { Badge, Spinner, type Tone } from "./ui";

const GROUNDING: Record<Grounding["status"], { tone: Tone; label: string; hint: string }> = {
  grounded: { tone: "green", label: "Grounded", hint: "Every sentence cites a source that supports it." },
  partially_grounded: {
    tone: "amber",
    label: "Partially grounded",
    hint: "Some sentences are uncited or only weakly supported by the cited sources.",
  },
  ungrounded: { tone: "red", label: "Ungrounded", hint: "The answer cites no supporting source." },
  not_applicable: { tone: "neutral", label: "Not checked", hint: "" },
};

export function UserQuestion({ turn }: { turn: TurnView }) {
  return (
    <div className="flex flex-col items-end">
      <div className="max-w-[85%] rounded-lg bg-zinc-900 px-3.5 py-2 whitespace-pre-wrap text-white">
        {turn.question}
      </div>
      {turn.standalone && (
        <p
          className="mt-1 flex max-w-[85%] items-start gap-1 text-[12px] text-zinc-500"
          title="Follow-up rewritten for retrieval"
        >
          <CornerDownRight className="mt-0.5 size-3 shrink-0" aria-hidden />
          <span>
            Searched for: <span className="text-zinc-700">{turn.standalone}</span>
          </span>
        </p>
      )}
    </div>
  );
}

export function AssistantTurn({
  turn,
  focused,
  selected,
  onSelect,
  onStop,
}: {
  turn: TurnView;
  focused: boolean;
  selected: number | null;
  onSelect: (n: number) => void;
  onStop?: () => void;
}) {
  const streaming = turn.state === "searching" || turn.state === "answering";
  return (
    <div
      className={clsx(
        "rounded-lg border bg-white px-4 py-3 transition-colors",
        focused ? "border-zinc-300" : "border-zinc-200",
      )}
      aria-busy={streaming}
    >
      {turn.state === "searching" && (
        <p className="flex items-center gap-2 text-zinc-500">
          <Search className="size-3.5" aria-hidden /> Searching the documents…
        </p>
      )}

      {turn.state === "refused" && (
        <div className="flex items-start gap-2 text-zinc-700">
          <ShieldAlert className="mt-0.5 size-4 shrink-0 text-zinc-400" aria-hidden />
          <div>
            <p className="font-medium">Not enough evidence to answer</p>
            <p className="text-[13px] text-zinc-500">{refusalText(turn.response?.refusal_reason)}</p>
          </div>
        </div>
      )}

      {turn.state !== "searching" && turn.state !== "refused" && turn.text && (
        <AnswerText
          text={turn.text}
          sourceCount={turn.sources.length}
          selected={focused ? selected : null}
          onSelect={onSelect}
        />
      )}

      {turn.state === "answering" && !turn.text && (
        <p className="flex items-center gap-2 text-zinc-500">
          <Spinner className="size-3.5" /> Reading {turn.sources.length} source
          {turn.sources.length === 1 ? "" : "s"}…
        </p>
      )}

      {(turn.state === "failed" || turn.state === "stopped") && (
        <p
          role={turn.state === "failed" ? "alert" : undefined}
          className={clsx(
            "mt-1 flex items-start gap-1.5 text-[13px]",
            turn.state === "failed" ? "text-red-700" : "text-zinc-500",
          )}
        >
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          {turn.error}
        </p>
      )}

      {streaming && onStop && (
        <div className="mt-2">
          <button
            type="button"
            onClick={onStop}
            className="inline-flex items-center gap-1 rounded border border-zinc-200 px-2 py-0.5 text-[12px] text-zinc-600 hover:bg-zinc-50"
          >
            <Square className="size-2.5 fill-current" aria-hidden /> Stop
          </button>
        </div>
      )}

      {turn.response && turn.state === "answered" && <AnswerFooter response={turn.response} />}
      {turn.response && turn.state === "refused" && <Timings response={turn.response} />}
    </div>
  );
}

/** Readable text for the backend's answer warnings (unknown codes are shown as they are). */
const WARNING_TEXT: Record<string, string> = {
  evidence_gate_disabled_without_reranking: "Reranking was off, so the evidence check was skipped",
  best_source_exceeds_context_budget: "The best source was longer than the context budget",
  instructions_removed_from_sources:
    "Instruction-like text in a source was ignored (possible prompt injection)",
  answer_truncated: "The answer hit the token limit and may be cut off",
  verification_failed: "The verification pass could not run",
};

function AnswerFooter({ response }: { response: TurnResponse }) {
  const grounding = response.grounding ? GROUNDING[response.grounding.status] : null;
  const g = response.grounding;
  const notes: string[] = [];
  if (g?.invalid_citations.length) notes.push(`Cites missing source ${g.invalid_citations.join(", ")}`);
  if (g?.unsupported_numbers.length)
    notes.push(`Numbers not found in the cited sources: ${g.unsupported_numbers.join(", ")}`);
  if (g?.uncited_sentences.length) notes.push(`${g.uncited_sentences.length} sentence(s) without a citation`);
  if (response.verification?.verdict === "unsupported")
    notes.push("The verification pass found unsupported claims");
  for (const warning of response.warnings) notes.push(WARNING_TEXT[warning] ?? warning);

  return (
    <div className="mt-3 border-t border-zinc-100 pt-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {grounding && g?.status !== "not_applicable" && (
          <span title={grounding.hint}>
            <Badge tone={grounding.tone}>{grounding.label}</Badge>
          </span>
        )}
        {response.verification && (
          <Badge tone={response.verification.verdict === "supported" ? "green" : "amber"}>
            Verified: {response.verification.verdict}
          </Badge>
        )}
        {response.llm?.finish_reason === "length" && <Badge tone="amber">Cut off at the token limit</Badge>}
      </div>
      {notes.length > 0 && (
        <ul className="mt-1.5 space-y-0.5 text-[12px] text-amber-800">
          {notes.map((note) => (
            <li key={note}>· {note}</li>
          ))}
        </ul>
      )}
      <Timings response={response} />
    </div>
  );
}

function Timings({ response }: { response: TurnResponse }) {
  const t = response.timings_ms;
  const parts: string[] = [];
  if (response.rewrite.rewritten) parts.push(`rewrite ${formatMs(response.rewrite.duration_ms)}`);
  if (t.retrieval !== undefined) parts.push(`retrieval ${formatMs(t.retrieval)}`);
  if (t.time_to_first_token !== undefined) parts.push(`first token ${formatMs(t.time_to_first_token)}`);
  if (t.generation !== undefined) parts.push(`generation ${formatMs(t.generation)}`);
  if (t.verification !== undefined) parts.push(`verification ${formatMs(t.verification)}`);
  if (t.total !== undefined) parts.push(`total ${formatMs(t.total)}`);
  const llm = response.llm;
  if (llm?.completion_tokens) parts.push(`${llm.completion_tokens} tokens generated`);
  return <p className="mt-1.5 text-[11.5px] text-zinc-400 tabular-nums">{parts.join(" · ")}</p>;
}
