import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { ChunkingConfig, ChunkingStats } from "../api/chunking";
import { document, knowledgeBase } from "../test/fixtures";
import { jsonResponse, mockApi } from "../test/mockApi";
import { renderApp } from "../test/render";

function stats(overrides: Partial<ChunkingStats>): ChunkingStats {
  return {
    chunk_count: 5,
    tokens: { min: 40, max: 77, mean: 64, median: 66, p90: 75, stdev: 10 },
    below_min_count: 0,
    above_max_count: 0,
    coverage: 1,
    redundancy: 0,
    sentence_boundary_rate: 1,
    block_boundary_rate: 1,
    multi_section_count: 0,
    multi_page_count: 0,
    elapsed_ms: 4,
    ...overrides,
  };
}

const kb = knowledgeBase();

function routes() {
  return {
    "GET /knowledge-bases": () => jsonResponse([kb]),
    "GET /knowledge-bases/kb1/conversations": () =>
      jsonResponse({ items: [], total: 0, limit: 100, offset: 0 }),
    "GET /knowledge-bases/kb1/documents": () =>
      jsonResponse([document(), document({ id: "doc2", filename: "draft.docx", status: "processing" })]),
    "POST /documents/doc1/chunking/compare": ({ body }: { body: unknown }) => {
      const configs = (body as { configs: ChunkingConfig[] }).configs;
      return jsonResponse({
        document_id: "doc1",
        total_tokens: 320,
        results: configs.map((config, i) => ({
          config,
          tokenizer: "bge",
          stats: stats({ chunk_count: 5 - i, redundancy: i === 0 ? 0 : 0.1 }),
        })),
      });
    },
    "POST /documents/doc1/chunking/preview": ({ body }: { body: unknown }) =>
      jsonResponse({
        config: (body as { config: ChunkingConfig }).config,
        tokenizer: "bge",
        total_tokens: 320,
        stats: stats({ chunk_count: 40 }),
        chunks: [
          {
            ordinal: 0,
            char_start: 0,
            char_end: 50,
            text: "Annual leave is 27 days.",
            token_count: 80,
            page_start: 2,
            page_end: 2,
            section_path: ["Leave"],
            section_paths: [["Leave"], ["Pay"]],
          },
        ],
      }),
    "PATCH /knowledge-bases/kb1": () => jsonResponse(kb),
    "POST /knowledge-bases/kb1/reprocess": () => jsonResponse({ queued_document_ids: ["doc1"] }, 202),
  };
}

describe("ChunkingPage", () => {
  it("compares strategies on a processed document and previews one", async () => {
    const api = mockApi(routes());
    const user = userEvent.setup();
    renderApp("/kb/kb1/chunking");

    // Only processed documents can be chunked.
    const select = await screen.findByLabelText("Document");
    expect(
      within(select)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["policy.pdf"]);

    // Starts from the knowledge base's sizes; overlap only for strategies that use it.
    expect(screen.getAllByLabelText("Size (tokens)").map((i) => (i as HTMLInputElement).value)).toEqual([
      "400",
      "400",
      "400",
    ]);
    expect(screen.getAllByLabelText("Overlap")).toHaveLength(2);

    await user.click(screen.getByRole("button", { name: "Add configuration" }));
    expect(screen.getByLabelText("Breakpoint pct.")).toHaveValue(95);
    await user.click(screen.getByRole("button", { name: "Remove configuration 3" }));
    await user.click(screen.getByRole("button", { name: "Compare" }));

    const table = await screen.findByRole("region", { name: /policy\.pdf: 320 tokens/ });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getByRole("rowheader").textContent)).toEqual([
      expect.stringMatching(/^structure 400/),
      expect.stringMatching(/^recursive 400\+60 in use/),
      expect.stringMatching(/^semantic 400/),
    ]);
    const sent = api.calls.find((c) => c.path.endsWith("/compare"))?.body as { configs: ChunkingConfig[] };
    expect(sent.configs.map((c) => c.strategy)).toEqual(["structure", "recursive", "semantic"]);

    await user.click(within(rows[2] as HTMLElement).getByRole("button", { name: "Preview" }));
    const preview = await screen.findByRole("region", { name: "Preview: semantic 400" });
    expect(within(preview).getByText("Annual leave is 27 days.")).toBeInTheDocument();
    expect(within(preview).getByText("2 sections")).toBeInTheDocument();
    expect(within(preview).getByText("First 1 of 40 chunks.")).toBeInTheDocument();
  });

  it("applies a configuration to the knowledge base and reprocesses", async () => {
    const api = mockApi(routes());
    const user = userEvent.setup();
    renderApp("/kb/kb1/chunking?document=doc1");

    await user.click(await screen.findByRole("button", { name: "Compare" }));
    const table = await screen.findByRole("region", { name: /320 tokens/ });
    const structure = within(table).getAllByRole("row")[1] as HTMLElement;
    await user.click(within(structure).getByRole("button", { name: "Use" }));
    await user.click(screen.getByRole("button", { name: "Apply and reprocess" }));

    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Apply and reprocess" })).not.toBeInTheDocument();
    });
    const patch = api.calls.find((c) => c.method === "PATCH");
    expect((patch?.body as { chunking: ChunkingConfig }).chunking.strategy).toBe("structure");
    // Settings change first, then the re-chunk.
    expect(
      api.calls.map((c) => c.path).filter((p) => p.startsWith("/knowledge-bases/kb1") && !p.endsWith("s")),
    ).toEqual(["/knowledge-bases/kb1"]);
    const order = api.calls.map((c) => `${c.method} ${c.path}`);
    expect(order.indexOf("POST /knowledge-bases/kb1/reprocess")).toBeGreaterThan(
      order.indexOf("PATCH /knowledge-bases/kb1"),
    );
  });

  it("points to uploads when nothing is processed", async () => {
    mockApi({ ...routes(), "GET /knowledge-bases/kb1/documents": () => jsonResponse([]) });
    renderApp("/kb/kb1/chunking");
    expect(await screen.findByText("No processed documents")).toBeInTheDocument();
  });
});
