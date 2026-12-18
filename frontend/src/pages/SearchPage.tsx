import { clsx } from "clsx";
import { ArrowDown, ArrowUp, LogIn, LogOut, Minus, Search } from "lucide-react";
import { useState } from "react";
import { useParams } from "react-router";

import { describeError } from "../api/client";
import { type SearchHit, type SearchMode, type SearchResponse, useRerankComparison } from "../api/search";
import { Button, EmptyState, ErrorNote, PageHeader, TextInput } from "../components/ui";
import { formatMs, formatPages } from "../lib/format";
import { type Move, origins, outcomes, overlap, totalMs } from "../lib/rerank";

function MoveBadge({ move }: { move: Move | undefined }) {
  if (!move) return null;
  const base = "inline-flex shrink-0 items-center gap-0.5 text-[11px] tabular-nums";
  switch (move.kind) {
    case "same":
      return (
        <span className={clsx(base, "text-zinc-400")}>
          <Minus className="size-3" aria-hidden /> same
        </span>
      );
    case "up":
      return (
        <span className={clsx(base, "text-emerald-700")}>
          <ArrowUp className="size-3" aria-hidden /> {move.by}
          <span className="sr-only"> places up</span>
        </span>
      );
    case "down":
      return (
        <span className={clsx(base, "text-zinc-500")}>
          <ArrowDown className="size-3" aria-hidden /> {move.by}
          <span className="sr-only"> places down</span>
        </span>
      );
    case "entered":
      return (
        <span className={clsx(base, "text-sky-700")}>
          <LogIn className="size-3" aria-hidden /> {move.from ? `from ${move.from}` : "new"}
        </span>
      );
    case "dropped":
      return (
        <span className={clsx(base, "text-zinc-500")}>
          <LogOut className="size-3" aria-hidden /> dropped
        </span>
      );
  }
}

function scoreLine(hit: SearchHit, reranked: boolean): string {
  const parts: string[] = [];
  if (reranked && hit.rerank_score != null) parts.push(`rerank ${hit.rerank_score.toFixed(4)}`);
  if (hit.fusion_score != null) parts.push(`RRF ${hit.fusion_score.toFixed(4)}`);
  if (hit.dense_rank != null)
    parts.push(
      `dense #${hit.dense_rank}${hit.dense_score != null ? ` (${hit.dense_score.toFixed(3)})` : ""}`,
    );
  if (hit.keyword_rank != null) parts.push(`BM25 #${hit.keyword_rank}`);
  return parts.join(" · ");
}

function HitList({
  title,
  response,
  moves,
  selected,
  onSelect,
}: {
  title: string;
  response: SearchResponse;
  moves: Map<string, Move>;
  selected: string | null;
  onSelect: (chunkId: string) => void;
}) {
  const total = totalMs(response);
  return (
    <section aria-label={title} className="min-w-0">
      <div className="mb-2 flex items-baseline justify-between gap-2">
        <h2 className="font-semibold text-zinc-900">{title}</h2>
        <span className="text-[12px] text-zinc-500 tabular-nums">
          {response.reranked && response.reranker_model
            ? `${response.reranker_model.split("/").pop() ?? ""} · `
            : ""}
          {formatMs(total)}
        </span>
      </div>
      <ol className="divide-y divide-zinc-100 rounded-lg border border-zinc-200 bg-white">
        {response.hits.map((hit) => {
          const pages = formatPages(hit.page_start ?? null, hit.page_end ?? null);
          return (
            <li key={hit.chunk_id}>
              <button
                type="button"
                onClick={() => {
                  onSelect(hit.chunk_id);
                }}
                aria-pressed={selected === hit.chunk_id}
                className={clsx(
                  "flex w-full items-start gap-2 px-3 py-2 text-left",
                  selected === hit.chunk_id ? "bg-sky-50" : "hover:bg-zinc-50",
                )}
              >
                <span className="w-5 shrink-0 pt-px text-right text-[12px] text-zinc-500 tabular-nums">
                  {hit.rank}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-medium text-zinc-900">
                    {hit.filename}
                    {pages && <span className="font-normal text-zinc-500"> · {pages}</span>}
                  </span>
                  {hit.section_path.length > 0 && (
                    <span className="block truncate text-[12px] text-zinc-500">
                      {hit.section_path.join(" › ")}
                    </span>
                  )}
                  <span className="mt-0.5 line-clamp-2 text-[12.5px] text-zinc-600">{hit.text}</span>
                  <span className="mt-0.5 block text-[11px] text-zinc-400 tabular-nums">
                    {scoreLine(hit, response.reranked)}
                  </span>
                </span>
                <MoveBadge move={moves.get(hit.chunk_id)} />
              </button>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

const TIMING_NAMES: Record<string, string> = {
  embed_query: "Embed query",
  dense_search: "Dense search",
  keyword_search: "Keyword search",
  resolve: "Fuse and load chunks",
  rerank: "Rerank",
};

export function SearchPage() {
  const { kbId = "" } = useParams();
  const compare = useRerankComparison(kbId);
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const [topK, setTopK] = useState(10);
  const [selected, setSelected] = useState<string | null>(null);
  const data = compare.data;
  const stats = data ? overlap(data.before.hits, data.after.hits) : null;

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="Search"
        description="Run a query and compare the ranking before and after the cross-encoder reranks it. No answer is generated."
      />
      <div className="flex-1 space-y-5 overflow-y-auto px-4 py-6 md:px-8">
        <form
          className="flex max-w-4xl flex-wrap items-end gap-3"
          onSubmit={(event) => {
            event.preventDefault();
            const q = query.trim();
            if (!q) return;
            setSelected(null);
            compare.mutate({ query: q, mode, top_k: topK });
          }}
        >
          <div className="min-w-64 flex-1">
            <label
              htmlFor="search-query"
              className="mb-1 block text-[11px] font-medium text-zinc-500 uppercase"
            >
              Query
            </label>
            <TextInput
              id="search-query"
              value={query}
              maxLength={2000}
              placeholder="e.g. How many days of annual leave?"
              onChange={(event) => {
                setQuery(event.target.value);
              }}
            />
          </div>
          <div>
            <label
              htmlFor="search-mode"
              className="mb-1 block text-[11px] font-medium text-zinc-500 uppercase"
            >
              Retrieval
            </label>
            <select
              id="search-mode"
              value={mode}
              onChange={(event) => {
                setMode(event.target.value as SearchMode);
              }}
              className="h-8 rounded-md border border-zinc-200 bg-white px-2 text-[13px]"
            >
              <option value="hybrid">Hybrid (RRF)</option>
              <option value="dense">Dense</option>
              <option value="keyword">Keyword (BM25)</option>
            </select>
          </div>
          <div>
            <label htmlFor="search-k" className="mb-1 block text-[11px] font-medium text-zinc-500 uppercase">
              Top k
            </label>
            <select
              id="search-k"
              value={topK}
              onChange={(event) => {
                setTopK(Number(event.target.value));
              }}
              className="h-8 rounded-md border border-zinc-200 bg-white px-2 text-[13px]"
            >
              {[5, 10, 20].map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </div>
          <Button type="submit" variant="primary" loading={compare.isPending} disabled={!query.trim()}>
            <Search className="size-3.5" /> Compare
          </Button>
        </form>

        {compare.isError && <ErrorNote>{describeError(compare.error)}</ErrorNote>}
        {!data && !compare.isPending && !compare.isError && (
          <EmptyState icon={<Search className="size-6" />} title="Compare rankings">
            Each query runs twice: once ranked by fusion alone, once reranked by the cross-encoder.
          </EmptyState>
        )}
        {data && stats && (
          <>
            <p className="text-[13px] text-zinc-600">
              {data.after.hits.length === 0
                ? "No matches."
                : `${stats.shared} of ${data.after.hits.length} results appear in both lists; reranking ${
                    stats.firstChanged ? "changed" : "kept"
                  } the top result. Reranking added ${formatMs(data.after.timings_ms.rerank)}.`}
            </p>
            <div className="grid gap-5 lg:grid-cols-2">
              <HitList
                title="Before reranking"
                response={data.before}
                moves={outcomes(data.before.hits, data.after.hits)}
                selected={selected}
                onSelect={setSelected}
              />
              <HitList
                title="After reranking"
                response={data.after}
                moves={origins(data.before.hits, data.after.hits)}
                selected={selected}
                onSelect={setSelected}
              />
            </div>
            <details className="max-w-xl text-[12.5px] text-zinc-600">
              <summary className="cursor-pointer text-zinc-700">Timings and candidate counts</summary>
              <table className="mt-2 w-full tabular-nums">
                <thead className="text-zinc-500">
                  <tr>
                    <th className="py-1 text-left font-medium">Stage</th>
                    <th className="py-1 text-right font-medium">Before</th>
                    <th className="py-1 text-right font-medium">After</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    ...new Set([
                      ...Object.keys(data.before.timings_ms),
                      ...Object.keys(data.after.timings_ms),
                    ]),
                  ].map((name) => (
                    <tr key={name} className="border-t border-zinc-100">
                      <td className="py-1">{TIMING_NAMES[name] ?? name}</td>
                      <td className="py-1 text-right">{formatMs(data.before.timings_ms[name])}</td>
                      <td className="py-1 text-right">{formatMs(data.after.timings_ms[name])}</td>
                    </tr>
                  ))}
                  <tr className="border-t border-zinc-200 font-medium text-zinc-800">
                    <td className="py-1">Total</td>
                    <td className="py-1 text-right">{formatMs(totalMs(data.before))}</td>
                    <td className="py-1 text-right">{formatMs(totalMs(data.after))}</td>
                  </tr>
                  {Object.entries(data.after.candidates).map(([name, n]) => (
                    <tr key={`c-${name}`} className="border-t border-zinc-100">
                      <td className="py-1">{name} candidates</td>
                      <td className="py-1 text-right">{data.before.candidates[name] ?? "–"}</td>
                      <td className="py-1 text-right">{n}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </details>
          </>
        )}
      </div>
    </div>
  );
}
