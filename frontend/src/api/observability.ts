import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { request } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type TraceSummary = Schemas["TraceSummary"];
export type TraceRead = Schemas["TraceRead"];
export type TraceList = Schemas["TraceList"];
export type Distribution = Schemas["Distribution"];
export type TraceKind = "answer" | "conversation_turn" | "search" | "document";

export const TRACE_KINDS: { value: TraceKind; label: string }[] = [
  { value: "conversation_turn", label: "Conversation turns" },
  { value: "answer", label: "Answers (API)" },
  { value: "search", label: "Searches" },
  { value: "document", label: "Document processing" },
];

export interface Filters {
  kind: TraceKind;
  hours: number;
  knowledgeBaseId: string;
}

function query(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  return search.toString();
}

export const SUMMARY_REFRESH_MS = 15_000;

export function useTraceSummary(filters: Filters) {
  return useQuery({
    queryKey: ["observability", "summary", filters],
    queryFn: () =>
      request<TraceSummary>(
        `/observability/summary?${query({ kind: filters.kind, hours: filters.hours, knowledge_base_id: filters.knowledgeBaseId })}`,
      ),
    placeholderData: keepPreviousData,
    refetchInterval: SUMMARY_REFRESH_MS,
  });
}

export function useTraces(filters: Filters & { status: string; limit: number }) {
  return useQuery({
    queryKey: ["observability", "traces", filters],
    queryFn: () =>
      request<TraceList>(
        `/observability/traces?${query({
          kind: filters.kind,
          status: filters.status,
          knowledge_base_id: filters.knowledgeBaseId,
          limit: filters.limit,
        })}`,
      ),
    placeholderData: keepPreviousData,
    refetchInterval: SUMMARY_REFRESH_MS,
  });
}

export function useTrace(id: string | null) {
  return useQuery({
    queryKey: ["observability", "trace", id],
    queryFn: () => request<TraceRead>(`/observability/traces/${id ?? ""}`),
    enabled: id !== null,
  });
}

export function useServerConfig() {
  return useQuery({
    queryKey: ["observability", "config"],
    queryFn: () => request<Record<string, unknown>>("/observability/config"),
  });
}
