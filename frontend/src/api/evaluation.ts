/**
 * Evaluation runs. The API types the run but leaves `result` as an object: its shape is the
 * `results.json` the evaluation writes (app/services/evaluation/experiment.py), typed here.
 * Tests load a real results.json to keep this in step.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { json, request } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];
export type EvaluationSummary = Schemas["EvaluationSummary"];
export type EvaluationDetail = Schemas["EvaluationDetail"];
export type Preset = Schemas["PresetRead"];
export type Dataset = Schemas["DatasetRead"];
export type ExperimentConfig = Schemas["ExperimentConfig"];
export type ChunkingConfig = Schemas["ChunkingConfig"];

export type RunStatus = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface Progress {
  stage: string;
  done: number;
  total: number;
}

export interface IndexSetup {
  chunking: ChunkingConfig;
  embedding_model: string | null;
  contextual_headers: boolean | null;
}

export interface RankedHit {
  rank: number;
  file: string;
  section: string;
  pages: (number | null)[];
  relevant: boolean;
  score: number;
  pre_rerank_rank: number | null;
}

export interface RetrievalQuestion {
  question_id: string;
  question?: string; // added in M10; older results lack it
  answerable: boolean;
  tags: string[];
  metrics: Record<string, number>;
  top_rerank_score: number | null;
  latency_ms: number;
  ranking: RankedHit[];
}

export interface CalibrationRow {
  threshold: number;
  answerable_passed: number;
  answerable_total: number;
  unanswerable_blocked: number;
  unanswerable_total: number;
}

export interface RetrievalEntry {
  label: string;
  variant: { index: IndexSetup; mode: "dense" | "keyword" | "hybrid"; rerank: boolean };
  embedding_model: string;
  reranker_model: string | null;
  chunks: number;
  indexing_ms: number;
  summary: {
    questions: number;
    metrics: Record<string, number>;
    latency_ms: { p50: number; p95: number };
    by_tag: Record<string, { n: number } & Record<string, number>>;
  };
  questions: RetrievalQuestion[];
  threshold_calibration?: CalibrationRow[];
}

export interface AnswerQuestion {
  id: string;
  tags: string[];
  question: string;
  expected_answer: string | null;
  answer: string;
  status: "answered" | "refused" | "failed";
  refusal_reason: string | null;
  correct_refusal_decision: boolean;
  key_fact_recall?: number | null;
  correct?: boolean | null;
  citations: number[];
  citation_precision?: number | null;
  citation_recall?: number | null;
  grounding: string | null;
  unsupported_numbers: string[];
  verification: string | null;
  answer_relevance?: number | null;
  top_rerank_score: number | null;
  timings_ms: Record<string, number>;
  error?: string;
}

export interface AnswerEntry {
  name: string;
  index: string;
  llm_model: string | null;
  generation: Record<string, number | boolean | null>;
  summary: {
    answerable: {
      n: number;
      answered: number;
      accuracy: number | null;
      key_fact_recall: number | null;
      citation_precision: number | null;
      citation_recall: number | null;
      context_precision: number | null;
      context_recall: number | null;
      answer_relevance: number | null;
      false_refusals: number;
    };
    unanswerable: { n: number; refused: number; refusal_reasons: Record<string, number> };
    refusal_decision_accuracy: number | null;
    grounding_vs_correctness: Record<string, Record<string, number>>;
    verification_vs_correctness: Record<string, Record<string, number>>;
    latency_ms: { total_p50?: number; total_p95?: number; first_token_p50?: number };
    prompt_tokens_mean: number | null;
  };
  questions: AnswerQuestion[];
}

export interface EvaluationResult {
  name: string;
  description: string;
  dataset: { name: string; description: string; questions: number; answerable: number };
  started_at: string;
  finished_at: string;
  duration_s: number;
  environment: Record<string, string | number>;
  retrieval: RetrievalEntry[];
  answers: AnswerEntry[];
}

export const evaluationKeys = {
  runs: ["evaluations"] as const,
  run: (id: string) => ["evaluations", id] as const,
  presets: ["evaluation", "presets"] as const,
  datasets: ["evaluation", "datasets"] as const,
};

export const RUN_POLL_MS = 2000;

export function isActive(status: string): boolean {
  return status === "queued" || status === "running";
}

export function useEvaluations() {
  return useQuery({
    queryKey: evaluationKeys.runs,
    queryFn: () => request<Schemas["EvaluationList"]>("/evaluations"),
    refetchInterval: (query) =>
      query.state.data?.items.some((r) => isActive(r.status)) ? RUN_POLL_MS : false,
  });
}

export function useEvaluation(id: string) {
  return useQuery({
    queryKey: evaluationKeys.run(id),
    queryFn: () => request<EvaluationDetail>(`/evaluations/${id}`),
    refetchInterval: (query) => (query.state.data && isActive(query.state.data.status) ? RUN_POLL_MS : false),
  });
}

export function usePresets() {
  return useQuery({
    queryKey: evaluationKeys.presets,
    queryFn: () => request<Preset[]>("/evaluation/presets"),
  });
}

export function useDatasets() {
  return useQuery({
    queryKey: evaluationKeys.datasets,
    queryFn: () => request<Dataset[]>("/evaluation/datasets"),
  });
}

export function useStartEvaluation() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (preset: string) => request<EvaluationSummary>("/evaluations", json("POST", { preset })),
    onSuccess: () => client.invalidateQueries({ queryKey: evaluationKeys.runs }),
  });
}

export function useRunAction() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: "cancel" | "delete" }) =>
      action === "cancel"
        ? request(`/evaluations/${id}/cancel`, { method: "POST" })
        : request<undefined>(`/evaluations/${id}`, { method: "DELETE" }),
    onSettled: (_, __, { id }) =>
      Promise.all([
        client.invalidateQueries({ queryKey: evaluationKeys.runs }),
        client.invalidateQueries({ queryKey: evaluationKeys.run(id) }),
      ]),
  });
}

export function resultOf(run: EvaluationDetail | undefined): EvaluationResult | null {
  return run?.result ? (run.result as unknown as EvaluationResult) : null;
}

export function progressOf(run: EvaluationSummary): Progress | null {
  const p = run.progress as Partial<Progress> | null;
  return p && typeof p.stage === "string" && typeof p.total === "number" ? (p as Progress) : null;
}
