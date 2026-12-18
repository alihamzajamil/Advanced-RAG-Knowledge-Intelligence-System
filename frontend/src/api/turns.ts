import { ApiError, json, send } from "./client";
import { readSse } from "./sse";
import type { MessageCreate, TurnEvent } from "./types";

const EVENTS = new Set(["turn", "sources", "token", "done", "error"]);

/** POST a question to a conversation and yield its streamed events. */
export async function* streamTurn(
  conversationId: string,
  body: Omit<MessageCreate, "stream">,
  signal?: AbortSignal,
): AsyncGenerator<TurnEvent> {
  const response = await send(
    `/conversations/${conversationId}/messages`,
    json("POST", { ...body, stream: true }, signal),
  );
  if (!response.body) throw new ApiError(0, "no_body", "The server sent an empty response.");
  for await (const message of readSse(response.body)) {
    if (!EVENTS.has(message.event)) continue;
    const data: unknown = JSON.parse(message.data);
    yield { event: message.event, data } as TurnEvent;
  }
}
