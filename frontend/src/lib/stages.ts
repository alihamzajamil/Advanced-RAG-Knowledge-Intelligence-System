import type { Distribution } from "../api/observability";

export interface StageRow {
  name: string;
  depth: number;
  dist: Distribution;
}

const ORDER = [
  "embed_query",
  "dense_search",
  "keyword_search",
  "resolve",
  "rerank",
  "rewrite",
  "retrieval",
  "context",
  "time_to_first_token",
  "generation",
  "prompt",
  "decode",
  "verification",
  "total",
  "extract",
  "parse",
  "chunk",
  "embed",
  "index",
];

function rank(segment: string): number {
  const i = ORDER.indexOf(segment);
  return i === -1 ? ORDER.length : i;
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Stages in pipeline order, sub-stages (retrieval.dense_search …) under their parent. */
export function stageRows(stages: Record<string, Distribution>): StageRow[] {
  const key = (name: string) => {
    const [top = name, sub] = name.split(".");
    return [rank(top), top, sub === undefined ? -1 : rank(sub), sub ?? ""] as const;
  };
  return Object.entries(stages)
    .map(([name, dist]) => ({ name, depth: name.split(".").length - 1, dist }))
    .sort((a, b) => {
      const ka = key(a.name);
      const kb = key(b.name);
      return ka[0] - kb[0] || compare(ka[1], kb[1]) || ka[2] - kb[2] || compare(ka[3], kb[3]);
    });
}

/** "retrieval.dense_search" → "dense search" (the last segment, readable). */
export function stageName(name: string): string {
  return (name.split(".").pop() ?? name).replaceAll("_", " ");
}

export const STAGE_HELP: Record<string, string> = {
  rewrite: "Rewriting a follow-up into a standalone question",
  retrieval: "Search: embedding, dense and keyword search, fusion, reranking",
  context: "Choosing and packing evidence into the prompt",
  time_to_first_token: "From the start of the request to the first answer token",
  generation: "The LLM call, prompt processing and decoding",
  "generation.prompt": "Prompt processing (llama.cpp)",
  "generation.decode": "Token generation (llama.cpp)",
  verification: "The optional second pass that checks the answer",
  total: "The whole request",
};

/** A bucket start as a short label: time of day for short windows, date otherwise. */
export function bucketLabel(iso: string, bucketMinutes: number): string {
  const date = new Date(iso);
  if (bucketMinutes >= 24 * 60) return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  if (bucketMinutes >= 60 * 6)
    return date.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  return date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}
