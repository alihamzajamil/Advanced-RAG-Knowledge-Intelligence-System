import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, describeError } from "../api/client";
import { keys } from "../api/queries";
import { streamTurn } from "../api/turns";
import type { RetrievalSummary, Rewrite, Source, TurnResponse } from "../api/types";

export type TurnPhase = "searching" | "answering" | "done" | "error" | "stopped";

/** The turn being streamed, shown until the stored conversation includes it. */
export interface LiveTurn {
  conversationId: string;
  question: string;
  phase: TurnPhase;
  userMessageId: string | null;
  assistantMessageId: string | null;
  rewrite: Rewrite | null;
  sources: Source[];
  retrieval: RetrievalSummary | null;
  text: string;
  response: TurnResponse | null;
  error: string | null;
}

export function useTurnStream() {
  const client = useQueryClient();
  const [turn, setTurn] = useState<LiveTurn | null>(null);
  const controller = useRef<AbortController | null>(null);

  useEffect(() => () => controller.current?.abort(), []);

  const update = useCallback((patch: Partial<LiveTurn>) => {
    setTurn((current) => (current ? { ...current, ...patch } : current));
  }, []);

  const ask = useCallback(
    async (kbId: string, conversationId: string, question: string) => {
      controller.current?.abort();
      const abort = new AbortController();
      controller.current = abort;
      setTurn({
        conversationId,
        question,
        phase: "searching",
        userMessageId: null,
        assistantMessageId: null,
        rewrite: null,
        sources: [],
        retrieval: null,
        text: "",
        response: null,
        error: null,
      });
      let text = "";
      let finished = false;
      try {
        for await (const event of streamTurn(conversationId, { question }, abort.signal)) {
          switch (event.event) {
            case "turn":
              update({
                userMessageId: event.data.user_message_id,
                assistantMessageId: event.data.assistant_message_id,
                rewrite: event.data.rewrite,
              });
              break;
            case "sources":
              update({ sources: event.data.sources, retrieval: event.data.retrieval, phase: "answering" });
              break;
            case "token":
              text += event.data.text;
              update({ text, phase: "answering" });
              break;
            case "done":
              finished = true;
              update({
                phase: "done",
                response: event.data,
                text: event.data.answer,
                sources: event.data.sources,
              });
              break;
            case "error":
              finished = true;
              update({ phase: "error", error: event.data.error.message });
              break;
          }
        }
        if (!finished) {
          update({ phase: "error", error: "The connection closed before the answer finished." });
        }
      } catch (error) {
        if (error instanceof DOMException && error.name === "AbortError") {
          update({ phase: "stopped" });
        } else {
          const busy = error instanceof ApiError && error.status === 409;
          update({
            phase: "error",
            error: busy ? "This conversation is still answering a question." : describeError(error),
          });
        }
      } finally {
        if (controller.current === abort) controller.current = null;
        await Promise.all([
          client.invalidateQueries({ queryKey: keys.conversation(conversationId) }),
          client.invalidateQueries({ queryKey: keys.conversations(kbId) }),
        ]);
      }
    },
    [client, update],
  );

  /** Stop generating: the server records the answer as cancelled. */
  const stop = useCallback(() => {
    controller.current?.abort();
  }, []);

  const clear = useCallback(() => {
    setTurn(null);
  }, []);

  return { turn, ask, stop, clear };
}
