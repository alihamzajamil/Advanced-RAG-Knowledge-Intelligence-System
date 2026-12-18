import { useMutation, useQueryClient } from "@tanstack/react-query";

import { json, request } from "./client";
import { keys } from "./queries";
import type { components } from "./schema";
import type { KnowledgeBase } from "./types";

type Schemas = components["schemas"];
export type ChunkingConfig = Schemas["ChunkingConfig"];
export type ChunkingStats = Schemas["ChunkingStatsRead"];
export type CompareResponse = Schemas["CompareResponse"];
export type PreviewResponse = Schemas["PreviewResponse"];
export type Strategy = NonNullable<ChunkingConfig["strategy"]>;

export const STRATEGIES: { value: Strategy; label: string; help: string }[] = [
  { value: "structure", label: "Structure", help: "Follows headings and blocks; splits long sections" },
  { value: "recursive", label: "Recursive", help: "Splits on paragraphs, then lines, then sentences" },
  { value: "fixed", label: "Fixed", help: "Equal-sized windows with overlap" },
  {
    value: "semantic",
    label: "Semantic",
    help: "Splits where neighbouring sentences diverge in meaning (slower)",
  },
];

export const MAX_CONFIGS = 6;

export function useCompareChunking(documentId: string) {
  return useMutation({
    mutationFn: (configs: ChunkingConfig[]) =>
      request<CompareResponse>(`/documents/${documentId}/chunking/compare`, json("POST", { configs })),
  });
}

export function usePreviewChunking(documentId: string) {
  return useMutation({
    mutationFn: (config: ChunkingConfig) =>
      request<PreviewResponse>(
        `/documents/${documentId}/chunking/preview`,
        json("POST", { config, max_chunks: 30 }),
      ),
  });
}

/** Set a knowledge base's chunking; with `reprocess`, re-chunk its documents with it. */
export function useApplyChunking(knowledgeBaseId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ config, reprocess }: { config: ChunkingConfig; reprocess: boolean }) => {
      await request<KnowledgeBase>(
        `/knowledge-bases/${knowledgeBaseId}`,
        json("PATCH", { chunking: config }),
      );
      if (reprocess) await request(`/knowledge-bases/${knowledgeBaseId}/reprocess`, { method: "POST" });
    },
    onSettled: () =>
      Promise.all([
        client.invalidateQueries({ queryKey: keys.knowledgeBases }),
        client.invalidateQueries({ queryKey: keys.documents(knowledgeBaseId) }),
      ]),
  });
}
