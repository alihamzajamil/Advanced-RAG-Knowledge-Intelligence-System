/** Flatten a nested settings object into dotted keys, in order ("retrieval.top_k" → 10). */
export function flatten(value: unknown, prefix = ""): [string, string][] {
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    return Object.entries(value as Record<string, unknown>).flatMap(([key, v]) =>
      flatten(v, prefix ? `${prefix}.${key}` : key),
    );
  }
  return [[prefix, display(value)]];
}

export function display(value: unknown): string {
  if (value === null || value === undefined) return "–";
  if (typeof value === "boolean") return value ? "on" : "off";
  if (Array.isArray(value)) return value.map(display).join(", ") || "–";
  if (typeof value === "number") return String(value);
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

/** The environment variable that sets a setting (RAG_SECTION__FIELD), where one exists. */
export function envName(section: string, key: string): string | null {
  const settable = ["retrieval", "generation", "chunking", "conversations"];
  if (!settable.includes(section) || key.includes(".")) return null;
  return `RAG_${section.toUpperCase()}__${key.toUpperCase()}`;
}

export const SECTION_TITLES: Record<string, string> = {
  app: "Application",
  models: "Models",
  retrieval: "Retrieval",
  generation: "Generation",
  chunking: "Default chunking",
  conversations: "Conversations",
  vector_store: "Vector store",
  runtime: "Runtime",
};
