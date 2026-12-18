import { describe, expect, it } from "vitest";

import type { LiveTurn } from "../hooks/useTurnStream";
import { message, turnResponse } from "../test/fixtures";
import { mergeTurns, refusalText, storedTurns } from "./turns";

const user = (id: string, content: string, position: number) =>
  message({ id, role: "user", content, position });

describe("storedTurns", () => {
  it("pairs questions with their stored answers", () => {
    const response = turnResponse();
    const [turn] = storedTurns([
      user("m1", "How much leave?", 0),
      message({
        id: "m2",
        role: "assistant",
        position: 1,
        status: "answered",
        content: response.answer,
        answer: response,
      }),
    ]);
    expect(turn).toMatchObject({
      key: "m1",
      question: "How much leave?",
      state: "answered",
      text: response.answer,
    });
    expect(turn?.sources).toHaveLength(2);
  });

  it("shows the rewritten question of a follow-up", () => {
    const [turn] = storedTurns([
      message({
        id: "m3",
        role: "user",
        content: "and in 2025?",
        standalone_question: "How much leave in 2025?",
      }),
      message({ id: "m4", role: "assistant", status: "answered", answer: turnResponse() }),
    ]);
    expect(turn?.standalone).toBe("How much leave in 2025?");
  });

  it("maps stored errors: cancelled, interrupted and failed", () => {
    const turns = storedTurns([
      user("a", "q1", 0),
      message({ role: "assistant", status: "failed", answer: { error: { code: "cancelled" } } }),
      user("b", "q2", 2),
      message({ role: "assistant", status: "failed", answer: { error: { code: "interrupted" } } }),
      user("c", "q3", 4),
      message({
        role: "assistant",
        status: "failed",
        answer: { error: { code: "llm_unavailable", message: "LLM down" } },
      }),
    ]);
    expect(turns.map((t) => [t.state, t.error])).toEqual([
      ["stopped", "Stopped before the answer finished."],
      ["failed", "The server restarted while answering."],
      ["failed", "LLM down"],
    ]);
  });

  it("marks a pending answer as in progress and keeps a question with no answer", () => {
    const turns = storedTurns([
      user("a", "q1", 0),
      message({ role: "assistant", status: "pending" }),
      user("b", "q2", 2),
    ]);
    expect(turns.map((t) => t.state)).toEqual(["answering", "failed"]);
  });
});

describe("mergeTurns", () => {
  const live: LiveTurn = {
    conversationId: "c1",
    question: "q2",
    phase: "answering",
    userMessageId: "b",
    assistantMessageId: "b2",
    rewrite: null,
    sources: [],
    retrieval: null,
    text: "partial",
    response: null,
    error: null,
  };
  const stored = storedTurns([user("a", "q1", 0), user("b", "q2", 1)]);

  it("replaces the stored copy of the live turn and puts it last", () => {
    expect(mergeTurns(stored, live, "c1").map((t) => [t.key, t.state, t.text])).toEqual([
      ["a", "failed", ""],
      ["b", "answering", "partial"],
    ]);
  });

  it("shows the stored record once both copies are final", () => {
    const final = storedTurns([
      user("b", "q2", 0),
      message({ role: "assistant", status: "answered", content: "stored", answer: turnResponse() }),
    ]);
    expect(mergeTurns(final, { ...live, phase: "error", error: "closed" }, "c1")).toBe(final);
    expect(mergeTurns(final, live, "c1")[0]?.text).toBe("partial");
  });

  it("ignores a live turn of another conversation", () => {
    expect(mergeTurns(stored, live, "other")).toBe(stored);
  });
});

it("explains each refusal reason", () => {
  expect(refusalText("insufficient_evidence")).toMatch(/not relevant enough/);
  expect(refusalText(null)).toMatch(/could not be answered/);
});
