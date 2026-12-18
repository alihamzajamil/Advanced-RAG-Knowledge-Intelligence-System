import { clsx } from "clsx";
import { useEffect, useRef } from "react";

import type { Source } from "../api/types";
import { formatPages } from "../lib/format";

export function SourceList({
  sources,
  final,
  selected,
  onSelect,
}: {
  sources: Source[];
  /** False while the answer streams: which sources it cites is not known yet. */
  final: boolean;
  selected: number | null;
  onSelect: (n: number) => void;
}) {
  return (
    <ol className="space-y-2" aria-label="Sources">
      {sources.map((source) => (
        <SourceCard
          key={source.chunk_id}
          source={source}
          final={final}
          active={selected === source.number}
          onSelect={() => {
            onSelect(source.number);
          }}
        />
      ))}
    </ol>
  );
}

function SourceCard({
  source,
  final,
  active,
  onSelect,
}: {
  source: Source;
  final: boolean;
  active: boolean;
  onSelect: () => void;
}) {
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [active]);
  const pages = formatPages(source.page_start, source.page_end);
  const location = [pages, source.section_path.join(" › ") || null].filter(Boolean).join(" · ");

  return (
    <li
      ref={ref}
      className={clsx(
        "rounded-md border bg-white transition-colors",
        active ? "border-zinc-900 ring-1 ring-zinc-900" : "border-zinc-200",
      )}
    >
      <button type="button" onClick={onSelect} className="w-full px-3 py-2 text-left" aria-expanded={active}>
        <div className="flex items-center gap-2">
          <span
            className={clsx(
              "inline-flex h-[18px] min-w-[18px] items-center justify-center rounded px-1 text-[11px] font-semibold tabular-nums",
              final && source.cited ? "bg-zinc-900 text-white" : "bg-zinc-100 text-zinc-500",
            )}
          >
            {source.number}
          </span>
          <span
            className="min-w-0 flex-1 truncate text-[12.5px] font-medium text-zinc-800"
            title={source.filename}
          >
            {source.filename}
          </span>
          {source.rerank_score !== null && (
            <span className="text-[11px] text-zinc-400 tabular-nums" title="Cross-encoder relevance (0–1)">
              {source.rerank_score.toFixed(3)}
            </span>
          )}
        </div>
        {location && <p className="mt-0.5 truncate pl-[26px] text-[11.5px] text-zinc-500">{location}</p>}
        <p
          className={clsx(
            "mt-1.5 pl-[26px] text-[12px] whitespace-pre-wrap text-zinc-600",
            !active && "line-clamp-3",
          )}
        >
          {source.text}
        </p>
      </button>
      {final && !source.cited && (
        <p className="border-t border-zinc-100 px-3 py-1 pl-[38px] text-[11px] text-zinc-400">
          Given to the model, not cited
        </p>
      )}
    </li>
  );
}
