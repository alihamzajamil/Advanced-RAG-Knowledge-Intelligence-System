import { type ReactNode, useState } from "react";

import { INK } from "./palette";

export interface LegendItem {
  name: string;
  color: string;
  kind: "line" | "rect";
}

/**
 * Title, legend and a table-view toggle around a chart. The table view carries every value, so
 * nothing is reachable only by hovering.
 */
export function ChartFrame({
  title,
  subtitle,
  legend,
  table,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  legend?: LegendItem[];
  table: ReactNode;
  children: ReactNode;
}) {
  const [showTable, setShowTable] = useState(false);
  return (
    <figure className="min-w-0 rounded-lg border border-zinc-200 bg-white p-4">
      <figcaption className="mb-2 flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-[13px] font-semibold text-zinc-900">{title}</p>
          {subtitle && <p className="text-[12px] text-zinc-500">{subtitle}</p>}
        </div>
        <div className="flex items-center gap-3">
          {legend && legend.length > 1 && (
            <ul
              className="flex items-center gap-3 text-[12px]"
              style={{ color: INK.secondary }}
              aria-label="Legend"
            >
              {legend.map((item) => (
                <li key={item.name} className="flex items-center gap-1.5">
                  <svg width="14" height="10" aria-hidden>
                    {item.kind === "line" ? (
                      <line
                        x1="0"
                        y1="5"
                        x2="14"
                        y2="5"
                        stroke={item.color}
                        strokeWidth="2"
                        strokeLinecap="round"
                      />
                    ) : (
                      <rect x="2" y="0" width="10" height="10" rx="2" fill={item.color} />
                    )}
                  </svg>
                  {item.name}
                </li>
              ))}
            </ul>
          )}
          <button
            type="button"
            onClick={() => {
              setShowTable((v) => !v);
            }}
            aria-pressed={showTable}
            className="rounded border border-zinc-200 px-2 py-0.5 text-[11px] text-zinc-600 hover:bg-zinc-50"
          >
            {showTable ? "Show chart" : "Show table"}
          </button>
        </div>
      </figcaption>
      {showTable ? <div className="max-h-72 overflow-auto">{table}</div> : children}
    </figure>
  );
}

export function DataTable({ columns, rows }: { columns: string[]; rows: (string | number)[][] }) {
  return (
    <table className="w-full text-left text-[12px] tabular-nums">
      <thead className="text-zinc-500">
        <tr>
          {columns.map((c) => (
            <th key={c} className="border-b border-zinc-200 px-2 py-1 font-medium">
              {c}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} className="border-b border-zinc-100">
            {row.map((cell, j) => (
              <td key={j} className="px-2 py-1 text-zinc-700">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
