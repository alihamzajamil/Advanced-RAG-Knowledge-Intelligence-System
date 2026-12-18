import { clsx } from "clsx";
import type { ReactNode } from "react";

import { SERIES } from "./palette";

export interface BarRow {
  key: string;
  label: ReactNode;
  value: number | null;
  /** Shown at the bar's tip; defaults to the formatted value. */
  display?: string;
  /** Extra detail on hover/focus (also in the row's accessible name). */
  hint?: string;
  highlight?: boolean;
}

/**
 * Horizontal bars as a table: a label, a ≤12px bar from a shared baseline, and one number at
 * the tip. Being a table, it is its own table view; `max` fixes the scale (e.g. 1 for metrics).
 */
export function BarList({
  rows,
  format,
  max,
  caption,
}: {
  rows: BarRow[];
  format: (value: number) => string;
  max?: number;
  caption?: string;
}) {
  const top = max ?? Math.max(0, ...rows.map((r) => r.value ?? 0));
  return (
    <table className="w-full text-[12.5px]">
      {caption && <caption className="sr-only">{caption}</caption>}
      <tbody>
        {rows.map((row) => {
          const share = top > 0 && row.value !== null ? Math.max(0, row.value / top) : 0;
          return (
            <tr key={row.key} title={row.hint} className="group">
              <th scope="row" className="w-0 py-1 pr-3 text-left font-normal whitespace-nowrap text-zinc-700">
                {row.label}
              </th>
              <td className="w-full py-1">
                <div className="flex items-center gap-2">
                  <div
                    className="h-3 rounded-r-[4px] transition-opacity group-hover:opacity-80"
                    style={{
                      width: `${(share * 100).toFixed(1)}%`,
                      background: SERIES[0],
                      minWidth: row.value ? 2 : 0,
                    }}
                  />
                  <span
                    className={clsx(
                      "shrink-0 tabular-nums",
                      row.highlight ? "font-semibold text-zinc-900" : "text-zinc-600",
                    )}
                  >
                    {row.display ?? (row.value === null ? "–" : format(row.value))}
                  </span>
                </div>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
