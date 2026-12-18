/**
 * Splits an answer into text and citation segments. Accepts the forms the backend's grounding
 * check accepts: [Source 1], [Sources 1, 2], [1], [1, 3] (case-insensitive).
 */
export type Segment = { kind: "text"; text: string } | { kind: "citation"; numbers: number[] };

const CITATION = /\[(?:sources?\s+)?(\d+(?:\s*,\s*\d+)*)\]/gi;

export function splitCitations(text: string): Segment[] {
  const segments: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(CITATION)) {
    const start = match.index;
    if (start > last) segments.push({ kind: "text", text: text.slice(last, start) });
    const numbers = (match[1] ?? "").split(",").map((n) => Number.parseInt(n.trim(), 10));
    segments.push({ kind: "citation", numbers });
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ kind: "text", text: text.slice(last) });
  return segments;
}
