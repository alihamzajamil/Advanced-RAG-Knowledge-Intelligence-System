import { describe, expect, it } from "vitest";

import { parseBlock, readSse } from "./sse";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

async function collect(chunks: string[]) {
  const out = [];
  for await (const message of readSse(streamOf(chunks))) out.push(message);
  return out;
}

describe("parseBlock", () => {
  it("reads the event name and joins multi-line data", () => {
    expect(parseBlock("event: token\ndata: a\ndata: b")).toEqual({ event: "token", data: "a\nb" });
  });

  it("defaults the event name and skips comments and data-less blocks", () => {
    expect(parseBlock(": keep-alive\ndata: x")).toEqual({ event: "message", data: "x" });
    expect(parseBlock(": keep-alive")).toBeNull();
  });
});

describe("readSse", () => {
  it("reassembles events split across network chunks", async () => {
    const messages = await collect([
      "event: tok",
      'en\ndata: {"text":"Hel',
      'lo"}\n',
      "\nevent: done\ndata: {}\n\n",
    ]);
    expect(messages).toEqual([
      { event: "token", data: '{"text":"Hello"}' },
      { event: "done", data: "{}" },
    ]);
  });

  it("handles CRLF line endings and a final event without a trailing blank line", async () => {
    expect(await collect(["event: a\r\ndata: 1\r\n\r\nevent: b\r\ndata: 2"])).toEqual([
      { event: "a", data: "1" },
      { event: "b", data: "2" },
    ]);
  });

  it("decodes multi-byte characters split between chunks", async () => {
    const bytes = new TextEncoder().encode("data: café\n\n");
    const split = 9; // inside the two-byte "é"
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, split));
        controller.enqueue(bytes.slice(split));
        controller.close();
      },
    });
    const out = [];
    for await (const message of readSse(stream)) out.push(message);
    expect(out).toEqual([{ event: "message", data: "café" }]);
  });
});
