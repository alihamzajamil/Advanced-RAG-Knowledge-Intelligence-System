import type { ChunkingConfig, RetrievalEntry } from "../api/evaluation";

const MODE_NAMES = { dense: "Dense", keyword: "Keyword (BM25)", hybrid: "Hybrid (RRF)" } as const;

export function chunkingLabel(c: ChunkingConfig): string {
  const unit = c.size_unit === "words" ? "w" : "";
  return `${c.strategy} ${c.chunk_size}${unit}+${c.chunk_overlap}`;
}

/** The index a variant was evaluated on: chunking, plus embedding model and headers if set. */
export function indexLabel(entry: RetrievalEntry): string {
  const index = entry.variant.index;
  const parts = [chunkingLabel(index.chunking)];
  if (index.contextual_headers === false) parts.push("no headers");
  if (index.contextual_headers === true) parts.push("headers");
  if (index.embedding_model) parts.push(index.embedding_model.split("/").pop() ?? index.embedding_model);
  return parts.join(", ");
}

export function methodLabel(entry: RetrievalEntry): string {
  return `${MODE_NAMES[entry.variant.mode]}${entry.variant.rerank ? " + rerank" : ""}`;
}

/** The k values present in a summary's metrics (e.g. recall@1, recall@3 → [1, 3]). */
export function metricKs(entries: RetrievalEntry[]): number[] {
  const ks = new Set<number>();
  for (const e of entries) {
    for (const name of Object.keys(e.summary.metrics)) {
      const m = /@(\d+)$/.exec(name);
      if (m?.[1]) ks.add(Number(m[1]));
    }
  }
  return [...ks].sort((a, b) => a - b);
}

export interface Pivot {
  rows: string[];
  columns: string[];
  cell: (row: string, column: string) => RetrievalEntry | undefined;
}

/** Index setups × retrieval methods, in the order they were run. */
export function pivot(entries: RetrievalEntry[]): Pivot {
  const rows = [...new Set(entries.map(indexLabel))];
  const columns = [...new Set(entries.map(methodLabel))];
  const map = new Map(entries.map((e) => [`${indexLabel(e)}\u0000${methodLabel(e)}`, e]));
  return { rows, columns, cell: (row, column) => map.get(`${row}\u0000${column}`) };
}

export function best(entries: RetrievalEntry[], metric: string): number | null {
  const values = entries.map((e) => e.summary.metrics[metric]).filter((v): v is number => v !== undefined);
  return values.length ? Math.max(...values) : null;
}

export const METRIC_HELP: Record<string, string> = {
  mrr: "Mean reciprocal rank of the first relevant chunk",
  hit: "Questions with a relevant chunk in the top k",
  recall: "Share of the evidence quotes found in the top k",
  precision: "Share of the top k that is relevant",
  ndcg: "Ranking quality, rewarding relevant chunks near the top",
  document_recall: "Share of the expected documents in the top k",
  page_recall: "Share of the expected pages in the top k",
};

export function metricHelp(name: string): string {
  return METRIC_HELP[name.split("@")[0] ?? name] ?? name;
}

export function pct(value: number | null | undefined, digits = 0): string {
  return value == null ? "–" : `${(value * 100).toFixed(digits)}%`;
}

export function num(value: number | null | undefined, digits = 3): string {
  return value == null ? "–" : value.toFixed(digits);
}
