import type { SearchHit, SearchResponse } from "../api/search";

export type Move =
  | { kind: "same" }
  | { kind: "up" | "down"; by: number }
  | { kind: "entered"; from: number | null } // after reranking: came from below the top k
  | { kind: "dropped" }; // before reranking: fell out of the top k

/** For each hit before reranking: where it ended up afterwards. */
export function outcomes(before: SearchHit[], after: SearchHit[]): Map<string, Move> {
  const rankAfter = new Map(after.map((h) => [h.chunk_id, h.rank]));
  return new Map(
    before.map((h) => {
      const to = rankAfter.get(h.chunk_id);
      return [h.chunk_id, to === undefined ? { kind: "dropped" } : delta(h.rank, to)];
    }),
  );
}

/** For each hit after reranking: where it came from. */
export function origins(before: SearchHit[], after: SearchHit[]): Map<string, Move> {
  const rankBefore = new Map(before.map((h) => [h.chunk_id, h.rank]));
  return new Map(
    after.map((h) => {
      const from = rankBefore.get(h.chunk_id) ?? null;
      return [
        h.chunk_id,
        from === null ? { kind: "entered", from: h.pre_rerank_rank ?? null } : delta(from, h.rank),
      ];
    }),
  );
}

function delta(from: number, to: number): Move {
  if (from === to) return { kind: "same" };
  return to < from ? { kind: "up", by: from - to } : { kind: "down", by: to - from };
}

/** How much the two top-k lists share, and how far the order moved. */
export function overlap(before: SearchHit[], after: SearchHit[]): { shared: number; firstChanged: boolean } {
  const ids = new Set(before.map((h) => h.chunk_id));
  return {
    shared: after.filter((h) => ids.has(h.chunk_id)).length,
    firstChanged: before[0]?.chunk_id !== after[0]?.chunk_id,
  };
}

/** Search time: the sum of its stages (the API reports stages only). */
export function totalMs(response: SearchResponse): number {
  return Object.values(response.timings_ms).reduce((sum, ms) => sum + ms, 0);
}
