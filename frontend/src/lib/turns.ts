import type { MessageRead, Rewrite, Source, TurnResponse } from "../api/types";
import type { LiveTurn } from "../hooks/useTurnStream";

export type TurnState = "searching" | "answering" | "answered" | "refused" | "failed" | "stopped";

/** One question and its answer, from the stored conversation or the live stream. */
export interface TurnView {
  key: string;
  question: string;
  standalone: string | null;
  state: TurnState;
  text: string;
  sources: Source[];
  response: TurnResponse | null;
  error: string | null;
}

const REFUSALS: Record<string, string> = {
  no_results: "No passages in this knowledge base matched the question.",
  insufficient_evidence:
    "The best-matching passages were not relevant enough to answer from, so no answer was generated.",
  model_declined: "The model found no answer to this question in the retrieved sources.",
};

export function refusalText(reason: string | null | undefined): string {
  return (reason && REFUSALS[reason]) ?? "The question could not be answered from the documents.";
}

function standaloneOf(rewrite: Rewrite | null | undefined): string | null {
  if (!rewrite?.rewritten) return null;
  return rewrite.standalone_question !== rewrite.original_question ? rewrite.standalone_question : null;
}

interface StoredError {
  error: { code?: string; message?: string };
}

function isStoredError(answer: unknown): answer is StoredError {
  return typeof answer === "object" && answer !== null && "error" in answer;
}

function storedError(answer: StoredError): { state: TurnState; error: string } {
  const { code, message } = answer.error;
  if (code === "cancelled") return { state: "stopped", error: "Stopped before the answer finished." };
  if (code === "interrupted") return { state: "failed", error: "The server restarted while answering." };
  return { state: "failed", error: message ?? "The answer failed." };
}

/** Pair stored user and assistant messages into turns (positions alternate user, assistant). */
export function storedTurns(messages: MessageRead[]): TurnView[] {
  const turns: TurnView[] = [];
  for (let i = 0; i < messages.length; i++) {
    const user = messages[i];
    if (user?.role !== "user") continue;
    const assistant = messages[i + 1]?.role === "assistant" ? messages[i + 1] : undefined;
    if (assistant) i++;
    const view: TurnView = {
      key: user.id,
      question: user.content,
      standalone: user.standalone_question,
      state: "failed",
      text: assistant?.content ?? "",
      sources: [],
      response: null,
      error: null,
    };
    const answer: unknown = assistant?.answer;
    if (assistant?.status === "pending") {
      view.state = "answering";
    } else if (isStoredError(answer)) {
      Object.assign(view, storedError(answer));
    } else if (answer && typeof answer === "object") {
      const response = answer as TurnResponse;
      view.response = response;
      view.sources = response.sources;
      view.state = response.status;
      view.standalone ??= standaloneOf(response.rewrite);
    } else {
      view.error = "No answer was stored.";
    }
    turns.push(view);
  }
  return turns;
}

export function liveTurnView(turn: LiveTurn): TurnView {
  const state: TurnState =
    turn.phase === "done"
      ? (turn.response?.status ?? "answered")
      : turn.phase === "error"
        ? "failed"
        : turn.phase === "stopped"
          ? "stopped"
          : turn.phase;
  return {
    key: turn.userMessageId ?? "live",
    question: turn.question,
    standalone: standaloneOf(turn.rewrite),
    state,
    text: turn.text,
    sources: turn.sources,
    response: turn.response,
    error: turn.phase === "stopped" ? "Stopped before the answer finished." : turn.error,
  };
}

/**
 * Stored turns with the live one in place of (or after) its stored copy. Once the live turn has
 * finished and the stored copy is final too, the stored record is shown: it is what the server
 * kept, and it is what a reload would show.
 */
export function mergeTurns(stored: TurnView[], live: LiveTurn | null, conversationId: string): TurnView[] {
  if (live?.conversationId !== conversationId) return stored;
  const copy = stored.find((t) => t.key === live.userMessageId);
  const liveFinished = live.phase === "done" || live.phase === "error" || live.phase === "stopped";
  if (copy && liveFinished && copy.state !== "answering") return stored;
  const view = liveTurnView(live);
  const rest = live.userMessageId ? stored.filter((t) => t.key !== live.userMessageId) : stored;
  return [...rest, view];
}
