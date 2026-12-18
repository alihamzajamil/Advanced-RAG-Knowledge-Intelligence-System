import { describe, expect, it } from "vitest";

import { headersResult, smokeResult } from "../test/reports";
import { indexLabel, methodLabel, metricHelp, metricKs, num, pct, pivot } from "./evaluation";

describe("evaluation results", () => {
  it("finds the k values a run measured", () => {
    expect(metricKs(smokeResult.retrieval)).toEqual([1, 3, 5]);
  });

  it("pivots index setups against retrieval methods", () => {
    const table = pivot(headersResult.retrieval);
    expect(table.rows).toEqual(["structure 256+32, headers", "structure 256+32, no headers"]);
    expect(table.columns).toEqual(["Dense", "Dense + rerank", "Hybrid (RRF)", "Hybrid (RRF) + rerank"]);
    const cell = table.cell("structure 256+32, no headers", "Hybrid (RRF) + rerank");
    expect(cell?.label).toBe("structure/256+32 no-headers, hybrid + rerank");
    expect(table.cell("structure 256+32, headers", "Keyword (BM25)")).toBeUndefined();
  });

  it("labels variants", () => {
    const [plain, reranked] = smokeResult.retrieval;
    expect(plain && indexLabel(plain)).toBe("structure 256+32");
    expect(plain && methodLabel(plain)).toBe("Hybrid (RRF)");
    expect(reranked && methodLabel(reranked)).toBe("Hybrid (RRF) + rerank");
  });

  it("formats metrics", () => {
    expect(pct(0.9722, 1)).toBe("97.2%");
    expect(pct(null)).toBe("–");
    expect(num(0.87036)).toBe("0.870");
    expect(metricHelp("recall@5")).toMatch(/evidence quotes/);
    expect(metricHelp("unknown@1")).toBe("unknown@1");
  });
});
