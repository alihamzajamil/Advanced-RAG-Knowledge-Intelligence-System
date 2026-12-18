import { vi } from "vitest";

type Handler = (request: {
  method: string;
  url: URL;
  body: unknown;
  signal: AbortSignal | null;
}) => Response | Promise<Response>;

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** A response whose body streams the given SSE events; `hold` keeps it open until released. */
/** Like fetch, an aborted signal errors the body with an AbortError. */
export function sseResponse(
  events: [string, unknown][],
  options: { hold?: Promise<void>; signal?: AbortSignal | null } = {},
): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      options.signal?.addEventListener("abort", () => {
        controller.error(new DOMException("The operation was aborted.", "AbortError"));
      });
      for (const [event, data] of events) {
        controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
      }
      if (options.hold) await options.hold;
      if (!options.signal?.aborted) controller.close();
    },
  });
  return new Response(stream, { headers: { "Content-Type": "text/event-stream" } });
}

/** Route `fetch` calls by "METHOD /path" (path without the /api/v1 prefix). */
export function mockApi(routes: Record<string, Handler>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(
      typeof input === "string" ? input : input instanceof URL ? input.href : input.url,
      "http://localhost",
    );
    const method = (init.method ?? "GET").toUpperCase();
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const body: unknown = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    calls.push({ method, path, body });
    const handler = routes[`${method} ${path}`];
    if (!handler)
      return jsonResponse({ error: { code: "not_found", message: `No mock for ${method} ${path}` } }, 404);
    return handler({ method, url, body, signal: init.signal ?? null });
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, fetchMock };
}
