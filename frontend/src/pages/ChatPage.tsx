import { useQueryClient } from "@tanstack/react-query";
import { clsx } from "clsx";
import { BookOpen, FileText, MessagesSquare, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { describeError, json, request } from "../api/client";
import { keys, useConversation, useDocuments, useKnowledgeBases } from "../api/queries";
import type { Conversation } from "../api/types";
import { AssistantTurn, UserQuestion } from "../components/AssistantTurn";
import { Composer } from "../components/Composer";
import { SourceList } from "../components/SourceList";
import { EmptyState, ErrorNote, Spinner } from "../components/ui";
import { useTurnStreamContext } from "../hooks/turnStreamContext";
import { mergeTurns, storedTurns } from "../lib/turns";

interface Selection {
  turnKey: string;
  number: number;
}

/** Keyed by conversation, so selection and errors start fresh in each one. */
export function ChatPage() {
  const { conversationId } = useParams();
  return <Chat key={conversationId ?? "new"} />;
}

function Chat() {
  const { kbId = "", conversationId } = useParams();
  const navigate = useNavigate();
  const client = useQueryClient();
  const { turn: live, ask, stop } = useTurnStreamContext();
  const knowledgeBase = useKnowledgeBases().data?.find((kb) => kb.id === kbId);
  const documents = useDocuments(kbId);
  const conversation = useConversation(conversationId);
  const [selection, setSelection] = useState<Selection | null>(null);
  const [startError, setStartError] = useState<string | null>(null);
  // Below the lg breakpoint the sources panel is a drawer, opened by a citation or the header button.
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  const turns = useMemo(
    () =>
      conversationId ? mergeTurns(storedTurns(conversation.data?.messages ?? []), live, conversationId) : [],
    [conversation.data, live, conversationId],
  );
  const anyStreaming = live !== null && (live.phase === "searching" || live.phase === "answering");
  // llama-server answers one question at a time (one slot), so the app asks one at a time too.
  const busyElsewhere = anyStreaming && live.conversationId !== conversationId;

  // The source panel follows the selected turn, else the latest one with sources.
  const focused =
    turns.find((t) => t.key === selection?.turnKey) ??
    [...turns].reverse().find((t) => t.sources.length > 0) ??
    null;
  const focusedFinal = focused !== null && focused.state !== "searching" && focused.state !== "answering";
  const selectedNumber = focused && selection?.turnKey === focused.key ? selection.number : null;

  // Keep the newest text in view while streaming, unless the reader has scrolled up.
  const lastText = turns.at(-1)?.text.length ?? 0;
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 160) el.scrollTop = el.scrollHeight;
  }, [turns.length, lastText]);

  const submit = async (question: string) => {
    setStartError(null);
    let id = conversationId;
    if (!id) {
      try {
        const created = await request<Conversation>(
          `/knowledge-bases/${kbId}/conversations`,
          json("POST", { title: null }),
        );
        id = created.id;
        await client.invalidateQueries({ queryKey: keys.conversations(kbId) });
        void navigate(`/kb/${kbId}/chat/${id}`);
      } catch (error) {
        setStartError(describeError(error));
        return;
      }
    }
    setSelection(null);
    void ask(kbId, id, question);
  };

  const ready = documents.data?.filter((d) => d.status === "ready").length ?? 0;
  const processing = documents.data?.some((d) => d.status === "queued" || d.status === "processing");
  const noDocuments = documents.isSuccess && ready === 0;

  return (
    <div className="flex h-full min-h-0">
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center border-b border-zinc-200 bg-white px-4 md:px-6">
          <h1 className="truncate text-[14px] font-semibold">
            {conversationId ? (conversation.data?.title ?? " ") : "New conversation"}
          </h1>
          {knowledgeBase && (
            <span className="ml-2 truncate text-[12px] text-zinc-400">in {knowledgeBase.name}</span>
          )}
          <button
            type="button"
            onClick={() => {
              setSourcesOpen(true);
            }}
            aria-expanded={sourcesOpen}
            aria-controls="sources-panel"
            className="ml-auto inline-flex shrink-0 items-center gap-1.5 rounded-md border border-zinc-200 px-2 py-1 text-[12px] text-zinc-700 hover:bg-zinc-50 lg:hidden"
          >
            <BookOpen className="size-3.5" aria-hidden /> Sources
          </button>
        </header>

        <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-5 px-4 py-6 md:px-6">
            {conversation.isError && <ErrorNote>{describeError(conversation.error)}</ErrorNote>}
            {conversationId && conversation.isPending && <Spinner />}
            {!conversationId && (
              <EmptyState
                icon={<MessagesSquare className="size-6" />}
                title={`Ask ${knowledgeBase?.name ?? "this knowledge base"}`}
              >
                {noDocuments ? (
                  <>
                    {processing
                      ? "Documents are still processing. "
                      : "There are no processed documents yet. "}
                    <Link to={`/kb/${kbId}/documents`} className="font-medium text-zinc-800 underline">
                      {processing ? "See progress" : "Upload documents"}
                    </Link>
                  </>
                ) : (
                  <>
                    Answers are generated locally from {ready} document{ready === 1 ? "" : "s"}, with
                    citations you can check. Follow-up questions keep the conversation's context.
                  </>
                )}
              </EmptyState>
            )}
            {turns.map((turn) => (
              <div key={turn.key} className="space-y-2.5">
                <UserQuestion turn={turn} />
                <AssistantTurn
                  turn={turn}
                  focused={focused?.key === turn.key}
                  selected={selectedNumber}
                  onSelect={(number) => {
                    setSelection({ turnKey: turn.key, number });
                    setSourcesOpen(true);
                  }}
                  onStop={live?.userMessageId === turn.key || turn.key === "live" ? stop : undefined}
                />
              </div>
            ))}
          </div>
        </div>

        <div className="shrink-0 border-t border-zinc-200 bg-zinc-50 px-4 py-3 md:px-6">
          <div className="mx-auto max-w-3xl">
            {startError && (
              <div className="mb-2">
                <ErrorNote>{startError}</ErrorNote>
              </div>
            )}
            <Composer
              disabled={anyStreaming || noDocuments}
              inputDisabled={noDocuments}
              placeholder={
                noDocuments
                  ? "Upload documents to start asking questions"
                  : conversationId
                    ? "Ask a follow-up question…"
                    : "Ask a question about your documents…"
              }
              onSubmit={(question) => {
                void submit(question);
              }}
            />
            {busyElsewhere && (
              <p className="mt-1.5 text-[12px] text-zinc-600" role="status">
                Another conversation is still being answered.{" "}
                <Link to={`/kb/${kbId}/chat/${live.conversationId}`} className="font-medium underline">
                  Open it
                </Link>{" "}
                or wait: the local model answers one question at a time.
              </p>
            )}
            <p className="mt-1.5 text-[11px] text-zinc-400">
              Enter to send · Shift+Enter for a new line · answers are checked for citations, not guaranteed
              correct
            </p>
          </div>
        </div>
      </div>

      {sourcesOpen && (
        <div
          className="fixed inset-0 z-30 bg-zinc-900/20 lg:hidden"
          aria-hidden
          onClick={() => {
            setSourcesOpen(false);
          }}
        />
      )}
      <aside
        id="sources-panel"
        className={clsx(
          "shrink-0 flex-col border-l border-zinc-200 bg-zinc-50 lg:static lg:z-auto lg:flex lg:w-[380px] lg:shadow-none",
          sourcesOpen ? "fixed inset-y-0 right-0 z-40 flex w-full max-w-sm shadow-xl" : "hidden",
        )}
        aria-label="Sources panel"
      >
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-zinc-200 px-4">
          <h2 className="text-[13px] font-semibold">Sources</h2>
          {focused && focusedFinal && (
            <span className="ml-auto text-[11px] text-zinc-400">
              {focused.sources.filter((s) => s.cited).length} cited of {focused.sources.length}
            </span>
          )}
          <button
            type="button"
            onClick={() => {
              setSourcesOpen(false);
            }}
            aria-label="Close sources"
            className="rounded p-1 text-zinc-500 hover:bg-zinc-200/60 hover:text-zinc-900 lg:hidden"
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {focused ? (
            <SourceList
              sources={focused.sources}
              final={focusedFinal}
              selected={selectedNumber}
              onSelect={(number) => {
                setSelection({ turnKey: focused.key, number });
              }}
            />
          ) : (
            <EmptyState icon={<FileText className="size-5" />} title="No sources yet">
              The passages an answer is based on appear here. Click a citation to see its passage.
            </EmptyState>
          )}
        </div>
      </aside>
    </div>
  );
}
