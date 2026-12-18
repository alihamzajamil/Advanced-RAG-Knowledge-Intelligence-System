import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { SearchHit, SearchResponse } from "../api/search";
import { knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

function hit(id: string, rank: number, extra: Partial<SearchHit> = {}): SearchHit {
  return {
    rank,
    score: 0.03,
    dense_score: 0.7,
    dense_rank: rank,
    keyword_score: 3,
    keyword_rank: rank,
    fusion_score: 0.03,
    rerank_score: null,
    pre_rerank_rank: null,
    chunk_id: id,
    document_id: "doc1",
    filename: `${id}.pdf`,
    title: null,
    text: `Text of ${id}`,
    char_start: 0,
    char_end: 10,
    page_start: 1,
    page_end: 1,
    section_path: ["Leave"],
    section_paths: [["Leave"]],
    ...extra,
  };
}

function response(reranked: boolean, hits: SearchHit[]): SearchResponse {
  return {
    query: "leave",
    mode: "hybrid",
    reranked,
    embedding_model: "BAAI/bge-small-en-v1.5",
    reranker_model: reranked ? "cross-encoder/ms-marco-MiniLM-L6-v2" : null,
    candidates: { dense: 50, keyword: 20, fused: 60 },
    timings_ms: reranked
      ? { embed_query: 20, dense_search: 3, rerank: 700 }
      : { embed_query: 20, dense_search: 3 },
    hits,
  };
}

describe("SearchPage", () => {
  it("compares the ranking before and after reranking", async () => {
    const api = mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /knowledge-bases/kb1/conversations": () =>
        jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
      "POST /knowledge-bases/kb1/search": ({ body }) =>
        (body as { rerank: boolean }).rerank
          ? jsonResponse(
              response(true, [
                hit("b", 1, { pre_rerank_rank: 2, rerank_score: 0.99 }),
                hit("z", 2, { pre_rerank_rank: 17, rerank_score: 0.5 }),
              ]),
            )
          : jsonResponse(response(false, [hit("a", 1), hit("b", 2)])),
    });
    const user = userEvent.setup();
    renderApp("/kb/kb1/search");

    await user.type(await screen.findByLabelText("Query"), "parental leave");
    await user.selectOptions(screen.getByLabelText("Top k"), "5");
    await user.click(screen.getByRole("button", { name: "Compare" }));

    const before = await screen.findByRole("region", { name: "Before reranking" });
    const after = screen.getByRole("region", { name: "After reranking" });
    expect(within(before).getByText("dropped")).toBeInTheDocument();
    expect(within(after).getByText("from 17")).toBeInTheDocument();
    expect(within(after).getByText(/rerank 0\.9900/)).toBeInTheDocument();
    expect(
      screen.getByText(/1 of 2 results appear in both lists; reranking changed the top result/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Reranking added 700 ms/)).toBeInTheDocument();

    const bodies = api.calls.filter((c) => c.method === "POST").map((c) => c.body);
    expect(bodies).toEqual([
      { query: "parental leave", mode: "hybrid", top_k: 5, rerank: false },
      { query: "parental leave", mode: "hybrid", top_k: 5, rerank: true },
    ]);
  });
});
