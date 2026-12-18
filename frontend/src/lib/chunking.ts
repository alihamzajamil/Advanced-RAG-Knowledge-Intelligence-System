import type { ChunkingConfig, ChunkingStats } from "../api/chunking";

/** The server's defaults (ChunkingConfig in the API schema). */
export const DEFAULT_CHUNKING: ChunkingConfig = {
  strategy: "structure",
  size_unit: "tokens",
  chunk_size: 256,
  chunk_overlap: 32,
  min_chunk_size: 32,
  max_chunk_size: 480,
  semantic_breakpoint_percentile: 90,
  semantic_buffer_size: 1,
};

/** Three strategies at the knowledge base's sizes, to start a comparison from. */
export function defaultConfigs(base: ChunkingConfig = DEFAULT_CHUNKING): ChunkingConfig[] {
  return (["structure", "recursive", "fixed"] as const).map((strategy) => ({ ...base, strategy }));
}

export function configLabel(c: ChunkingConfig): string {
  const unit = c.size_unit === "words" ? " words" : "";
  const overlap = c.strategy === "fixed" || c.strategy === "recursive" ? `+${c.chunk_overlap}` : "";
  return `${c.strategy} ${c.chunk_size}${overlap}${unit}`;
}

/** Whether two configs chunk the same way (fields left out take the server defaults). */
export function sameConfig(a: ChunkingConfig, b: ChunkingConfig): boolean {
  const norm = (c: ChunkingConfig) => [
    c.strategy,
    c.size_unit,
    c.chunk_size,
    c.chunk_overlap,
    c.min_chunk_size,
    c.max_chunk_size,
    c.semantic_breakpoint_percentile,
    c.semantic_buffer_size,
  ];
  return JSON.stringify(norm(a)) === JSON.stringify(norm(b));
}

export interface StatColumn {
  label: string;
  help: string;
  value: (s: ChunkingStats) => number;
  format: (v: number) => string;
  /** Which direction is better, if either. */
  better?: "higher" | "lower";
}

const pct = (v: number) => `${(v * 100).toFixed(1)}%`;
const int = (v: number) => Math.round(v).toLocaleString();

export const STAT_COLUMNS: StatColumn[] = [
  { label: "Chunks", help: "Number of chunks", value: (s) => s.chunk_count, format: int },
  { label: "Median size", help: "Median chunk size in tokens", value: (s) => s.tokens.median, format: int },
  {
    label: "Size spread",
    help: "Standard deviation of chunk size, tokens",
    value: (s) => s.tokens.stdev,
    format: int,
    better: "lower",
  },
  { label: "Largest", help: "Largest chunk, tokens", value: (s) => s.tokens.max, format: int },
  {
    label: "Coverage",
    help: "Share of the text inside some chunk",
    value: (s) => s.coverage,
    format: pct,
    better: "higher",
  },
  {
    label: "Redundancy",
    help: "Extra tokens duplicated by overlap",
    value: (s) => s.redundancy,
    format: pct,
    better: "lower",
  },
  {
    label: "Sentence cuts",
    help: "Share of cuts at a sentence end",
    value: (s) => s.sentence_boundary_rate,
    format: pct,
    better: "higher",
  },
  {
    label: "Block cuts",
    help: "Share of cuts at a paragraph or block end",
    value: (s) => s.block_boundary_rate,
    format: pct,
    better: "higher",
  },
  {
    label: "Mixed sections",
    help: "Chunks mixing several sections",
    value: (s) => s.multi_section_count,
    format: int,
    better: "lower",
  },
  {
    label: "Undersized",
    help: "Chunks below the minimum size",
    value: (s) => s.below_min_count,
    format: int,
    better: "lower",
  },
  {
    label: "Oversized",
    help: "Chunks above the maximum size",
    value: (s) => s.above_max_count,
    format: int,
    better: "lower",
  },
  {
    label: "Time",
    help: "Chunking time",
    value: (s) => s.elapsed_ms,
    format: (v) => `${Math.round(v)} ms`,
    better: "lower",
  },
];

/** The best value of a column across results, if the column has a better direction. */
export function bestOf(column: StatColumn, stats: ChunkingStats[]): number | null {
  if (!column.better || stats.length < 2) return null;
  const values = stats.map(column.value);
  const best = column.better === "higher" ? Math.max(...values) : Math.min(...values);
  return values.every((v) => v === best) ? null : best;
}
