import { describe, expect, it, vi } from "vitest";

import { jsonResponse } from "../test/mockApi";
import { ApiError, describeError, request, toApiError } from "./client";

describe("toApiError", () => {
  it("reads the API's error body", async () => {
    const error = await toApiError(
      jsonResponse({ error: { code: "kb_not_found", message: "Not found", request_id: "r1" } }, 404),
    );
    expect(error).toMatchObject({ status: 404, code: "kb_not_found", message: "Not found", requestId: "r1" });
  });

  it("copes with a body that is not the API's error format", async () => {
    const error = await toApiError(new Response("<html>Bad gateway</html>", { status: 502 }));
    expect(error).toMatchObject({ status: 502, code: "http_error", message: "Request failed (HTTP 502)" });
  });
});

describe("request", () => {
  it("returns parsed JSON, and undefined for 204", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(jsonResponse({ ok: 1 }))
        .mockResolvedValueOnce(new Response(null, { status: 204 })),
    );
    await expect(request("/a")).resolves.toEqual({ ok: 1 });
    await expect(request("/b")).resolves.toBeUndefined();
  });

  it("turns a network failure into a readable ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error: unknown = await request("/a").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(describeError(error)).toMatch(/Cannot reach the API server/);
  });
});

describe("describeError", () => {
  it("explains a missing LLM server", () => {
    expect(describeError(new ApiError(503, "llm_unavailable", "x"))).toMatch(/run_llama_server/);
  });
});
