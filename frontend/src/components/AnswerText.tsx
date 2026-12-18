import { clsx } from "clsx";

import { splitCitations } from "../lib/citations";

/**
 * Answer text with its [Source n] citations as buttons that select the source. Plain text
 * (no Markdown rendering): paragraphs and line breaks are kept as the model wrote them.
 */
export function AnswerText({
  text,
  sourceCount,
  selected,
  onSelect,
}: {
  text: string;
  sourceCount: number;
  selected: number | null;
  onSelect: (n: number) => void;
}) {
  return (
    <div className="whitespace-pre-wrap text-zinc-800">
      {splitCitations(text).map((segment, i) =>
        segment.kind === "text" ? (
          <span key={i}>{segment.text}</span>
        ) : (
          <span key={i} className="whitespace-nowrap">
            {segment.numbers.map((n) => {
              const valid = n >= 1 && n <= sourceCount;
              return (
                <button
                  key={n}
                  type="button"
                  disabled={!valid}
                  onClick={() => {
                    onSelect(n);
                  }}
                  title={valid ? `Show source ${n}` : `Source ${n} does not exist`}
                  aria-label={valid ? `Source ${n}` : `Invalid citation ${n}`}
                  className={clsx(
                    "mx-0.5 inline-flex h-[18px] min-w-[18px] items-center justify-center rounded px-1 align-[1px] text-[11px] font-semibold tabular-nums transition-colors",
                    !valid && "bg-red-50 text-red-700 line-through",
                    valid && selected === n && "bg-zinc-900 text-white",
                    valid && selected !== n && "bg-zinc-200 text-zinc-700 hover:bg-zinc-300",
                  )}
                >
                  {n}
                </button>
              );
            })}
          </span>
        ),
      )}
    </div>
  );
}
