import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import answersConfig from "../../../evaluation/configs/answers.json?raw";
import smokeConfig from "../../../evaluation/configs/smoke.json?raw";
import { knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";
import { answersResult, evaluationRun } from "../test/reports";

const presets = [
  { file: "evaluation/configs/answers.json", config: JSON.parse(answersConfig) as unknown },
  { file: "evaluation/configs/smoke.json", config: JSON.parse(smokeConfig) as unknown },
];
const datasets = [
  {
    file: "evaluation/datasets/halvard.json",
    name: "halvard",
    description: "",
    questions: 43,
    answerable: 36,
    documents: [],
  },
];

const base = {
  "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
  "GET /evaluation/presets": () => jsonResponse(presets),
  "GET /evaluation/datasets": () => jsonResponse(datasets),
};

describe("EvaluationPage", () => {
  it("starts the quick smoke preset by default and opens the run", async () => {
    const running = evaluationRun({
      status: "running",
      result: null,
      finished_at: null,
      progress: { stage: "indexing: structure/256+32", done: 0, total: 1 },
    });
    const api = mockApi({
      ...base,
      "GET /evaluations": () => jsonResponse({ items: [] }),
      "POST /evaluations": () => jsonResponse(running, 202),
      "GET /evaluations/run1": () => jsonResponse(running),
    });
    const user = userEvent.setup();
    renderApp("/evaluation");

    expect(await screen.findByText("No evaluation runs yet")).toBeInTheDocument();
    expect(await screen.findByLabelText("Preset")).toHaveValue("smoke.json");
    expect(
      screen.getByText(/43 questions \(36 answerable\) · 2 retrieval variants · 1 answer variant/),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Run evaluation" }));

    expect(await screen.findByText(/Results appear when every variant has finished/)).toBeInTheDocument();
    expect(screen.getByRole("progressbar", { name: "indexing: structure/256+32" })).toHaveAttribute(
      "aria-valuenow",
      "0",
    );
    expect(api.calls.find((c) => c.method === "POST")?.body).toEqual({ preset: "smoke.json" });
  });

  it("allows one run at a time, and cancels a running one", async () => {
    let run = evaluationRun({ status: "running", result: null, finished_at: null });
    const api = mockApi({
      ...base,
      "GET /evaluations": () => jsonResponse({ items: [run] }),
      "POST /evaluations/run1/cancel": () => {
        run = { ...run, status: "cancelled" };
        return jsonResponse(run);
      },
    });
    const user = userEvent.setup();
    renderApp("/evaluation");

    expect(await screen.findByText(/One run at a time/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run evaluation" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Cancel smoke" }));
    expect(await screen.findByText("Cancelled")).toBeInTheDocument();
    expect(api.calls.some((c) => c.path === "/evaluations/run1/cancel")).toBe(true);
    expect(screen.getByRole("button", { name: "Run evaluation" })).toBeEnabled();
  });

  it("deletes a finished run after confirmation", async () => {
    let items = [evaluationRun()];
    const api = mockApi({
      ...base,
      "GET /evaluations": () => jsonResponse({ items }),
      "DELETE /evaluations/run1": () => {
        items = [];
        return jsonResponse(null, 204);
      },
    });
    const user = userEvent.setup();
    renderApp("/evaluation");

    expect(await screen.findByText("1 min 28 s")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Delete smoke" }));
    await user.click(screen.getByRole("button", { name: "Delete run" }));
    expect(await screen.findByText("No evaluation runs yet")).toBeInTheDocument();
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(true);
  });
});

describe("EvaluationRunPage", () => {
  it("shows retrieval and generation results from a real smoke run", async () => {
    mockApi({ ...base, "GET /evaluations/run1": () => jsonResponse(evaluationRun()) });
    const user = userEvent.setup();
    renderApp("/evaluation/run1");

    const comparison = await screen.findByRole("region", { name: "Strategy comparison" });
    const row = within(comparison).getByRole("row", { name: /structure 256\+32/ });
    expect(within(row).getAllByText("97.2%")).toHaveLength(2);

    await user.selectOptions(screen.getByLabelText("Metric"), "mrr");
    expect(within(row).getByText("0.940")).toBeInTheDocument();
    expect(within(row).getByText("0.958")).toBeInTheDocument();

    const rerank = screen.getByRole("region", { name: "Before and after reranking" });
    expect(within(rerank).getByText("▲ +0.019")).toBeInTheDocument();
    expect(within(rerank).getByText("22 ms → 752 ms")).toBeInTheDocument();

    expect(screen.getByRole("region", { name: "Evidence-gate calibration" })).toBeInTheDocument();

    const answers = screen.getByRole("region", { name: "Generation metrics" });
    expect(
      within(within(answers).getByRole("row", { name: /^Accuracy/ })).getByText("100%"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Report/ })).toHaveAttribute(
      "href",
      "/api/v1/evaluations/run1/report",
    );
  });

  it("filters to retrieval misses and shows a question's ranking", async () => {
    mockApi({ ...base, "GET /evaluations/run1": () => jsonResponse(evaluationRun()) });
    const user = userEvent.setup();
    renderApp("/evaluation/run1");

    const section = await screen.findByRole("region", { name: "Retrieval by question" });
    await user.click(within(section).getByLabelText("Only misses (3)"));
    const items = within(section).getAllByRole("button", { expanded: false });
    expect(items.map((b) => b.textContent.slice(0, 3))).toEqual(["q13", "q20", "q36"]);

    await user.click(within(section).getByRole("button", { name: /q13/ }));
    expect(within(section).getByText("first relevant at 3")).toBeInTheDocument();
    expect(within(section).getAllByLabelText("relevant")).toHaveLength(1);
  });

  it("compares answer variants side by side", async () => {
    const run = evaluationRun({
      name: "answers",
      result: answersResult as unknown as ReturnType<typeof evaluationRun>["result"],
    });
    mockApi({ ...base, "GET /evaluations/run1": () => jsonResponse(run) });
    const user = userEvent.setup();
    renderApp("/evaluation/run1");

    const answers = await screen.findByRole("region", { name: "Generation metrics" });
    for (const name of ["default + verification", "no reranking", "context budget 500"]) {
      expect(
        within(answers).getByRole("columnheader", { name: new RegExp(name.replace("+", "\\+")) }),
      ).toBeInTheDocument();
    }
    expect(
      within(within(answers).getByRole("row", { name: /^Latency p50/ })).getByText("10.8 s"),
    ).toBeInTheDocument();

    const detail = screen.getByRole("region", { name: "Answers by question" });
    await user.click(within(detail).getAllByRole("button", { expanded: false })[0] as HTMLElement);
    expect(within(detail).getByText("Expected")).toBeInTheDocument();
  });

  it("explains a failed run", async () => {
    mockApi({
      ...base,
      "GET /evaluations/run1": () =>
        jsonResponse(evaluationRun({ status: "failed", result: null, error: "LLM server unreachable" })),
    });
    renderApp("/evaluation/run1");
    expect(await screen.findByText("LLM server unreachable")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.queryByRole("link", { name: /Report/ })).not.toBeInTheDocument();
    });
  });
});
