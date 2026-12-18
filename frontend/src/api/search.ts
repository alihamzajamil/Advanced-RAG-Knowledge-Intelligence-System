import { useMutation } from "@tanstack/react-query";

import { json, request } from "./client";
import type { components } from "./schema";

export type SearchRequest = components["schemas"]["SearchRequest"];
export type SearchResponse = components["schemas"]["SearchResponse"];
export type SearchHit = components["schemas"]["SearchHitRead"];
export type SearchMode = "dense" | "keyword" | "hybrid";

export interface Comparison {
  before: SearchResponse;
  after: SearchResponse;
}

/**
 * The same query twice: without reranking (the fused ranking) and with it (the cross-encoder's
 * order over the top candidates). Run one after the other so the two timings don't contend.
 */
export function useRerankComparison(knowledgeBaseId: string) {
  return useMutation({
    mutationFn: async (body: Omit<SearchRequest, "rerank">): Promise<Comparison> => {
      const path = `/knowledge-bases/${knowledgeBaseId}/search`;
      const before = await request<SearchResponse>(path, json("POST", { ...body, rerank: false }));
      const after = await request<SearchResponse>(path, json("POST", { ...body, rerank: true }));
      return { before, after };
    },
  });
}
