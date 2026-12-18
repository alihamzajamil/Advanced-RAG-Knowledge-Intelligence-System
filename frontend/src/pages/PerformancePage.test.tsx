import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { TraceRead, TraceSummary } from "../api/observability";
import { knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

const dist = (p50: number, p95 = p50 * 2, count = 4) => ({ count, mean: p50, p50, p95, max: p95 });

function summary(kind: string, overrides: Partial<TraceSummary> = {}): TraceSummary {
  return {
    kind,
    since: "2026-12-16T10:00:00Z",
    until: "2026-12-17T10:00:00Z",
    count: 4,
    statuses: { answered: 3, refused: 1 },
    error_rate: 0,
    total_ms: dist(7830, 14500),
    stages_ms: {
      generation: dist(9000),
      retrieval: dist(747),
      "retrieval.rerank": dist(707),
      "retrieval.embed_query": dist(26),
    },
    values: { prompt: dist(720), decode_per_s: dist(9) },
    prompt_cache_hit_ratio: 0.53,
    timeseries: {
      bucket_minutes: 60,
      points: [
        { start: "2026-12-17T08:00:00Z", count: 0, failed: 0, p50_ms: null, p95_ms: null },
        { start: "2026-12-17T09:00:00Z", count: 4, failed: 1, p50_ms: 7830, p95_ms: 14500 },
      ],
    },
    slowest: [],
    ...overrides,
  };
}

const trace: TraceRead = {
  id: "t1",
  kind: "conversation_turn",
  status: "refused",
  request_id: "req-1",
  knowledge_base_id: "kb1",
  subject_id: "c1",
  total_ms: 681,
  stages: { retrieval: 677, "retrieval.rerank": 652 },
  attributes: { question: "Who is the CEO of Apple?", mode: "hybrid" },
  error: null,
  created_at: "2026-12-17T09:30:00Z",
};

describe("PerformancePage", () => {
  it("summarises latency, stages and recent requests for the chosen filters", async () => {
    const api = mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /observability/summary": ({ url }) =>
        jsonResponse(
          url.searchParams.get("kind") === "search"
            ? summary("search", { count: 0, statuses: {}, error_rate: null, stages_ms: {}, values: {} })
            : summary("conversation_turn"),
        ),
      "GET /observability/traces": () => jsonResponse({ items: [trace], total: 1, limit: 50, offset: 0 }),
    });
    const user = userEvent.setup();
    renderApp("/performance");

    expect(await screen.findByText("7.83 s")).toBeInTheDocument();
    expect(screen.getByText("53%")).toBeInTheDocument();
    expect(screen.getByText("3 answered, 1 refused")).toBeInTheDocument();

    // Stages in pipeline order, the slowest p50 sets the bar scale.
    const stages = screen.getByRole("region", { name: "Where the time goes" });
    expect(
      within(stages)
        .getAllByRole("rowheader")
        .map((h) => h.textContent),
    ).toEqual(["retrieval", "embed query", "rerank", "generation"]);
    expect(screen.getByText("Generation speed (tokens/s)")).toBeInTheDocument();

    // Charts carry a table view with every value.
    const [latency] = screen.getAllByRole("button", { name: "Show table" });
    await user.click(latency as HTMLElement);
    expect(screen.getByRole("cell", { name: "14.5 s" })).toBeInTheDocument();

    // A trace opens to its stages and attributes.
    await user.click(screen.getByRole("button", { name: /Who is the CEO of Apple\?/ }));
    expect(screen.getByText(/"request_id": "req-1"/)).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Request type"), "search");
    expect(await screen.findByText("No requests in this window")).toBeInTheDocument();
    expect(screen.queryByText("Prompt cache hits")).not.toBeInTheDocument();
    const last = api.calls.filter((c) => c.path === "/observability/summary").pop();
    expect(last).toBeDefined();
  });

  it("filters by window and knowledge base", async () => {
    const urls: URL[] = [];
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([knowledgeBase()]),
      "GET /observability/summary": ({ url }) => {
        urls.push(url);
        return jsonResponse(summary("conversation_turn"));
      },
      "GET /observability/traces": () => jsonResponse({ items: [], total: 0, limit: 50, offset: 0 }),
    });
    const user = userEvent.setup();
    renderApp("/performance");

    await screen.findByText("7.83 s");
    await user.selectOptions(screen.getByLabelText("Window"), "168");
    await user.selectOptions(screen.getByLabelText("Filter by knowledge base"), "kb1");
    await screen.findByText("7.83 s");
    const last = urls.at(-1);
    expect(last?.searchParams.get("hours")).toBe("168");
    expect(last?.searchParams.get("knowledge_base_id")).toBe("kb1");
    expect(last?.searchParams.get("kind")).toBe("conversation_turn");
  });
});

describe("SettingsPage", () => {
  const config = {
    app: { version: "0.1.0", environment: "development" },
    models: {
      llm: {
        base_url: "http://127.0.0.1:8080/",
        reachable: true,
        model: "qwen.gguf",
        context_size: 4096,
        slots: 1,
        build: "b1",
      },
      embedding: { model: "BAAI/bge-small-en-v1.5" },
    },
    retrieval: { mode: "hybrid", rerank: true },
  };

  it("shows the server's configuration and that the LLM is up", async () => {
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([]),
      "GET /observability/config": () => jsonResponse(config),
    });
    renderApp("/settings");
    expect(await screen.findByText("llama-server is running: qwen.gguf")).toBeInTheDocument();
    const retrieval = screen.getByRole("region", { name: "Retrieval" });
    expect(within(retrieval).getByTitle("RAG_RETRIEVAL__RERANK")).toHaveTextContent("rerank");
    expect(within(retrieval).getByText("on")).toBeInTheDocument();
    const models = screen.getByRole("region", { name: "Models" });
    expect(within(models).getByText("BAAI/bge-small-en-v1.5")).toBeInTheDocument();
    expect(within(models).queryByText(/llm/)).not.toBeInTheDocument();
  });

  it("says how to start the LLM when it is down", async () => {
    mockApi({
      "GET /knowledge-bases": () => jsonResponse([]),
      "GET /observability/config": () =>
        jsonResponse({
          ...config,
          models: { llm: { base_url: "http://127.0.0.1:8080/", reachable: false } },
        }),
    });
    renderApp("/settings");
    expect(await screen.findByText("llama-server is not reachable")).toBeInTheDocument();
    expect(screen.getByText(/scripts\/run_llama_server\.sh/)).toBeInTheDocument();
  });
});
