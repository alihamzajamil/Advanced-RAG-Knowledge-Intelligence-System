import { useRef, useState } from "react";

import { ChartFrame, DataTable } from "./ChartFrame";
import { INK, SERIES, niceCountMax, niceMax, ticks } from "./palette";
import { useWidth } from "./useWidth";

const HEIGHT = 160;
const PAD = { top: 12, right: 12, bottom: 28, left: 52 };

/** One series of columns: ≤24px wide, 4px rounded tops, a per-column hover/focus tooltip. */
export function ColumnChart({
  title,
  subtitle,
  x,
  values,
  format,
  detail,
  integer = false,
}: {
  title: string;
  subtitle?: string;
  x: string[];
  values: number[];
  format: (value: number) => string;
  /** Whole-number axis steps (for counts). */
  integer?: boolean;
  /** Extra tooltip line for a column (e.g. failures). */
  detail?: (index: number) => string | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const width = useWidth(box);
  const [active, setActive] = useState<number | null>(null);
  const top = Math.max(0, ...values);
  const max = integer ? niceCountMax(top) : niceMax(top);
  const plotW = width - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const band = x.length ? plotW / x.length : plotW;
  const barW = Math.max(2, Math.min(24, band - 2));
  const yAt = (v: number) => PAD.top + plotH - (plotH * v) / max;
  const labelEvery = Math.max(1, Math.ceil(x.length / Math.max(2, Math.floor(plotW / 90))));

  const column = (i: number, v: number) => {
    const x0 = PAD.left + band * i + (band - barW) / 2;
    const h = (plotH * v) / max;
    if (h <= 0) return "";
    const r = Math.min(4, barW / 2, h);
    const y0 = PAD.top + plotH - h;
    const base = PAD.top + plotH;
    return `M${x0},${base}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}H${x0 + barW - r}Q${x0 + barW},${y0} ${x0 + barW},${y0 + r}V${base}Z`;
  };

  return (
    <ChartFrame
      title={title}
      subtitle={subtitle}
      table={
        <DataTable
          columns={["", title]}
          rows={x.map((label, i) => [
            label,
            format(values[i] ?? 0) + (detail?.(i) ? ` (${detail(i) ?? ""})` : ""),
          ])}
        />
      }
    >
      <div ref={box} className="relative w-full min-w-0 overflow-hidden">
        <svg width={width} height={HEIGHT} role="img" aria-label={title} className="block">
          {ticks(max).map((t) => (
            <g key={t}>
              <line
                x1={PAD.left}
                x2={PAD.left + plotW}
                y1={yAt(t)}
                y2={yAt(t)}
                stroke={t === 0 ? INK.axis : INK.grid}
              />
              <text
                x={PAD.left - 8}
                y={yAt(t)}
                dy="0.32em"
                textAnchor="end"
                fontSize="11"
                fill={INK.secondary}
              >
                {format(t)}
              </text>
            </g>
          ))}
          {x.map((label, i) =>
            i % labelEvery === 0 ? (
              <text
                key={i}
                x={PAD.left + band * i + band / 2}
                y={HEIGHT - 8}
                textAnchor="middle"
                fontSize="11"
                fill={INK.secondary}
              >
                {label}
              </text>
            ) : null,
          )}
          {values.map((v, i) => (
            <g
              key={i}
              tabIndex={0}
              role="img"
              aria-label={`${x[i] ?? ""}: ${format(v)}${detail?.(i) ? `, ${detail(i) ?? ""}` : ""}`}
              onPointerEnter={() => {
                setActive(i);
              }}
              onPointerLeave={() => {
                setActive(null);
              }}
              onFocus={() => {
                setActive(i);
              }}
              onBlur={() => {
                setActive(null);
              }}
              className="outline-none"
            >
              <rect x={PAD.left + band * i} y={PAD.top} width={band} height={plotH} fill="transparent" />
              <path d={column(i, v)} fill={SERIES[0]} opacity={active === null || active === i ? 1 : 0.55} />
            </g>
          ))}
        </svg>
        {active !== null && (
          <div
            role="status"
            className="pointer-events-none absolute top-1 z-10 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 text-[12px] shadow-sm"
            style={
              PAD.left + band * active > width / 2
                ? { right: width - (PAD.left + band * active) + 4 }
                : { left: PAD.left + band * (active + 1) + 4 }
            }
          >
            <p className="text-zinc-500">{x[active]}</p>
            <p className="font-semibold text-zinc-900 tabular-nums">{format(values[active] ?? 0)}</p>
            {detail?.(active) && <p className="text-zinc-500">{detail(active)}</p>}
          </div>
        )}
      </div>
    </ChartFrame>
  );
}
