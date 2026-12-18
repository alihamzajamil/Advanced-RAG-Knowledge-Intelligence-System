/**
 * Real evaluation results from the repository (evaluation/reports), so the hand-written result
 * types are tested against what the backend actually writes.
 */
import answersRaw from "../../../evaluation/reports/answers/results.json?raw";
import headersRaw from "../../../evaluation/reports/contextual-headers/results.json?raw";
import smokeRaw from "../../../evaluation/reports/smoke/results.json?raw";
import type { EvaluationDetail, EvaluationResult } from "../api/evaluation";

export const smokeResult = JSON.parse(smokeRaw) as EvaluationResult;
export const answersResult = JSON.parse(answersRaw) as EvaluationResult;
export const headersResult = JSON.parse(headersRaw) as EvaluationResult;

export function evaluationRun(overrides: Partial<EvaluationDetail> = {}): EvaluationDetail {
  return {
    id: "run1",
    name: "smoke",
    status: "completed",
    progress: { stage: "answers: default", done: 3, total: 3 },
    error: null,
    created_at: "2026-12-17T09:00:00Z",
    started_at: "2026-12-17T09:00:01Z",
    finished_at: "2026-12-17T09:01:29Z",
    config: {},
    result: smokeResult as unknown as EvaluationDetail["result"],
    ...overrides,
  };
}
