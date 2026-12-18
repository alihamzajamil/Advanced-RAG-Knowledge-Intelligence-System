import { describe, expect, it } from "vitest";

import { splitCitations } from "./citations";

describe("splitCitations", () => {
  it("splits [Source n] citations out of the text", () => {
    expect(splitCitations("Leave is 25 days [Source 1]. Carry-over [Source 2].")).toEqual([
      { kind: "text", text: "Leave is 25 days " },
      { kind: "citation", numbers: [1] },
      { kind: "text", text: ". Carry-over " },
      { kind: "citation", numbers: [2] },
      { kind: "text", text: "." },
    ]);
  });

  it("accepts the other forms the backend accepts", () => {
    const citations = (text: string) =>
      splitCitations(text).flatMap((s) => (s.kind === "citation" ? [s.numbers] : []));
    expect(citations("a [Sources 1, 3] b [2] c [4,5] d [source 6]")).toEqual([[1, 3], [2], [4, 5], [6]]);
  });

  it("leaves other brackets alone", () => {
    expect(splitCitations("see [note] and [Source x]")).toEqual([
      { kind: "text", text: "see [note] and [Source x]" },
    ]);
  });

  it("handles text with no citations and empty text", () => {
    expect(splitCitations("plain")).toEqual([{ kind: "text", text: "plain" }]);
    expect(splitCitations("")).toEqual([]);
  });
});
