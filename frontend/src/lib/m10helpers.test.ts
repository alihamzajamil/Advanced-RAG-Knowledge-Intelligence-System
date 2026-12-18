import { describe, expect, it } from "vitest";

import type { SearchHit, SearchResponse } from "../api/search";
import { niceCountMax, niceMax, ticks } from "../components/charts/palette";
import { DEFAULT_CHUNKING, STAT_COLUMNS, bestOf, configLabel, sameConfig } from "./chunking";
import { envName, flatten } from "./config";
import { formatDuration } from "./format";
import { presetScope } from "./presets";
import { origins, outcomes, overlap, totalMs } from "./rerank";
import { stageName, stageRows } from "./stages";

const hit = (chunk_id: string, rank: number, pre_rerank_rank: number | null = null) =>
  ({ chunk_id, rank, pre_rerank_rank }) as SearchHit;

describe("rerank comparison", () => {
  const before = [hit("a", 1), hit("b", 2), hit("c", 3)];
  const after = [hit("b", 1, 2), hit("a", 2, 1), hit("z", 3, 17)];

  it("says where each hit went", () => {
    expect(Object.fromEntries(outcomes(before, after))).toEqual({
      a: { kind: "down", by: 1 },
      b: { kind: "up", by: 1 },
      c: { kind: "dropped" },
    });
  });

  it("says where each reranked hit came from", () => {
    expect(Object.fromEntries(origins(before, after))).toEqual({
      b: { kind: "up", by: 1 },
      a: { kind: "down", by: 1 },
      z: { kind: "entered", from: 17 },
    });
  });

  it("summarises the overlap", () => {
    expect(overlap(before, after)).toEqual({ shared: 2, firstChanged: true });
    expect(overlap(before, before)).toEqual({ shared: 3, firstChanged: false });
  });

  it("totals the search stages", () => {
    expect(
      totalMs({ timings_ms: { embed_query: 20, dense_search: 3, rerank: 700 } } as unknown as SearchResponse),
    ).toBe(723);
  });
});

describe("stages", () => {
  const d = { count: 1, mean: 1, p50: 1, p95: 1, max: 1 };
  it("orders stages as the pipeline runs, sub-stages under their parent", () => {
    const names = stageRows({
      generation: d,
      "retrieval.rerank": d,
      context: d,
      "retrieval.dense_search": d,
      retrieval: d,
      "generation.decode": d,
      "generation.prompt": d,
      "retrieval.embed_query": d,
      rewrite: d,
      unknown_stage: d,
    }).map((r) => r.name);
    expect(names).toEqual([
      "rewrite",
      "retrieval",
      "retrieval.embed_query",
      "retrieval.dense_search",
      "retrieval.rerank",
      "context",
      "generation",
      "generation.prompt",
      "generation.decode",
      "unknown_stage",
    ]);
  });

  it("names stages readably", () => {
    expect(stageName("retrieval.dense_search")).toBe("dense search");
    expect(stageName("time_to_first_token")).toBe("time to first token");
  });
});

describe("chunking", () => {
  it("labels configurations, with overlap only where it applies", () => {
    expect(configLabel({ ...DEFAULT_CHUNKING, strategy: "fixed", chunk_overlap: 64 })).toBe("fixed 256+64");
    expect(configLabel(DEFAULT_CHUNKING)).toBe("structure 256");
    expect(configLabel({ ...DEFAULT_CHUNKING, size_unit: "words", chunk_size: 200 })).toBe(
      "structure 200 words",
    );
  });

  it("compares configurations by value", () => {
    expect(sameConfig(DEFAULT_CHUNKING, { ...DEFAULT_CHUNKING })).toBe(true);
    expect(sameConfig(DEFAULT_CHUNKING, { ...DEFAULT_CHUNKING, chunk_size: 512 })).toBe(false);
  });

  it("picks the best value only where one direction is better and values differ", () => {
    const stats = (redundancy: number, chunk_count: number) =>
      ({ redundancy, chunk_count }) as Parameters<typeof bestOf>[1][number];
    const redundancy = STAT_COLUMNS.find((c) => c.label === "Redundancy");
    const chunks = STAT_COLUMNS.find((c) => c.label === "Chunks");
    if (!redundancy || !chunks) throw new Error("missing columns");
    expect(bestOf(redundancy, [stats(0.1, 2), stats(0, 5)])).toBe(0);
    expect(bestOf(redundancy, [stats(0, 2), stats(0, 5)])).toBeNull();
    expect(bestOf(chunks, [stats(0, 2), stats(0, 5)])).toBeNull();
  });
});

describe("settings", () => {
  it("flattens nested settings", () => {
    expect(flatten({ a: 1, b: { c: true, d: [1, 2], e: null } })).toEqual([
      ["a", "1"],
      ["b.c", "on"],
      ["b.d", "1, 2"],
      ["b.e", "–"],
    ]);
  });

  it("names the environment variable for settable sections", () => {
    expect(envName("retrieval", "rerank_candidates")).toBe("RAG_RETRIEVAL__RERANK_CANDIDATES");
    expect(envName("runtime", "python")).toBeNull();
  });
});

describe("presets", () => {
  it("counts the variants a preset runs", () => {
    const preset = {
      file: "evaluation/configs/x.json",
      config: {
        name: "x",
        dataset: "d.json",
        description: "",
        retrieval: {
          k: [5],
          matrix: {
            chunking: [DEFAULT_CHUNKING, DEFAULT_CHUNKING],
            mode: ["dense", "hybrid", "keyword"],
            rerank: [true, false],
          },
        },
        answers: { variants: [{}, {}] },
      },
    } as unknown as Parameters<typeof presetScope>[0];
    expect(presetScope(preset)).toEqual({ retrieval: 12, answers: 2 });
  });
});

describe("axes and durations", () => {
  it("rounds axis maxima to clean values", () => {
    expect([0, 0.8, 7, 13, 2400].map(niceMax)).toEqual([1, 1, 10, 20, 2500]);
    expect(ticks(20)).toEqual([0, 5, 10, 15, 20]);
  });

  it("keeps count axes on whole numbers", () => {
    expect([0, 4, 9, 13, 97].map((v) => niceCountMax(v))).toEqual([4, 4, 12, 20, 100]);
  });

  it("formats run durations", () => {
    expect(formatDuration(42_400)).toBe("42 s");
    expect(formatDuration(88_000)).toBe("1 min 28 s");
    expect(formatDuration(4_330_000)).toBe("1 h 12 min");
    expect(formatDuration(null)).toBe("–");
  });
});
