import type { Preset } from "../api/evaluation";

export const DEFAULT_PRESET = "smoke.json";

/** How many retrieval and answer variants a preset runs. */
export function presetScope(preset: Preset): { retrieval: number; answers: number } {
  const plan = preset.config.retrieval;
  let retrieval = 0;
  if (plan) {
    const m: Partial<NonNullable<typeof plan.matrix>> = plan.matrix ?? {};
    const len = (values: unknown[] | undefined, fallback = 1) => (values?.length ? values.length : fallback);
    retrieval =
      len(m.chunking) * len(m.contextual_headers) * len(m.embedding_model) * len(m.mode) * len(m.rerank);
  }
  return { retrieval, answers: preset.config.answers?.variants.length ?? 0 };
}

export function presetFile(preset: Preset): string {
  return preset.file.split("/").pop() ?? preset.file;
}
