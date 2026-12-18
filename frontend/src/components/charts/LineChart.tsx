import { type KeyboardEvent, type PointerEvent, useRef, useState } from "react";

import { ChartFrame, DataTable } from "./ChartFrame";
import { INK, SERIES, niceMax, ticks } from "./palette";
import { useWidth } from "./useWidth";

export interface LineSeries {
  name: string;
  values: (number | null)[];
}

const HEIGHT = 200;
const PAD = { top: 12, right: 96, bottom: 28, left: 52 };

/**
 * Lines over an ordered x axis: 2px lines, end dots with a surface ring, a crosshair that snaps
 * to the nearest x, one tooltip listing every series, keyboard stepping, and end labels.
 */
export function LineChart({
  title,
  subtitle,
  x,
  series,
  format,
  yMax,
  reference,
}: {
  title: string;
  subtitle?: string;
  x: string[];
  series: LineSeries[];
  format: (value: number) => string;
  yMax?: number;
  reference?: { index: number; label: string };
}) {
  const box = useRef<HTMLDivElement>(null);
  const width = useWidth(box);
  const [active, setActive] = useState<number | null>(null);

  const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const max = yMax ?? niceMax(Math.max(0, ...all));
  const plotW = width - PAD.left - PAD.right;
  const plotH = HEIGHT - PAD.top - PAD.bottom;
  const xAt = (i: number) => PAD.left + (x.length <= 1 ? plotW / 2 : (plotW * i) / (x.length - 1));
  const yAt = (v: number) => PAD.top + plotH - (plotH * v) / max;
  const labelEvery = Math.max(1, Math.ceil(x.length / Math.max(2, Math.floor(plotW / 90))));

  const path = (values: (number | null)[]) => {
    let d = "";
    let pen = false;
    values.forEach((v, i) => {
      if (v === null) {
        pen = false;
        return;
      }
      d += `${pen ? "L" : "M"}${xAt(i).toFixed(1)},${yAt(v).toFixed(1)}`;
      pen = true;
    });
    return d;
  };

  const onMove = (event: PointerEvent<SVGRectElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    const px = ((event.clientX - rect.left) / rect.width) * plotW;
    const i = x.length <= 1 ? 0 : Math.round((px / plotW) * (x.length - 1));
    setActive(Math.min(x.length - 1, Math.max(0, i)));
  };
  const onKey = (event: KeyboardEvent<SVGSVGElement>) => {
    if (event.key === "ArrowRight") setActive((a) => Math.min(x.length - 1, (a ?? -1) + 1));
    else if (event.key === "ArrowLeft") setActive((a) => Math.max(0, (a ?? x.length) - 1));
    else return;
    event.preventDefault();
  };

  const lastIndex = (values: (number | null)[]) => {
    for (let i = values.length - 1; i >= 0; i--) if (values[i] !== null) return i;
    return -1;
  };

  return (
    <ChartFrame
      title={title}
      subtitle={subtitle}
      legend={series.map((s, i) => ({ name: s.name, color: SERIES[i] ?? INK.secondary, kind: "line" }))}
      table={
        <DataTable
          columns={["", ...series.map((s) => s.name)]}
          rows={x.map((label, i) => [
            label,
            ...series.map((s) => (s.values[i] == null ? "–" : format(s.values[i]))),
          ])}
        />
      }
    >
      <div ref={box} className="relative w-full min-w-0 overflow-hidden">
        <svg
          width={width}
          height={HEIGHT}
          role="img"
          aria-label={`${title}. Use the left and right arrow keys to read values.`}
          tabIndex={0}
          onKeyDown={onKey}
          onBlur={() => {
            setActive(null);
          }}
          className="block focus-visible:outline-2 focus-visible:outline-zinc-900"
        >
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
                className="tabular-nums"
              >
                {format(t)}
              </text>
            </g>
          ))}
          {x.map((label, i) =>
            i % labelEvery === 0 || i === x.length - 1 ? (
              <text key={i} x={xAt(i)} y={HEIGHT - 8} textAnchor="middle" fontSize="11" fill={INK.secondary}>
                {label}
              </text>
            ) : null,
          )}
          {reference && (
            <g>
              <line
                x1={xAt(reference.index)}
                x2={xAt(reference.index)}
                y1={PAD.top}
                y2={PAD.top + plotH}
                stroke={INK.secondary}
                strokeWidth="1.5"
                strokeDasharray="6 4"
              />
              <text x={xAt(reference.index) + 4} y={PAD.top + 10} fontSize="11" fill={INK.secondary}>
                {reference.label}
              </text>
            </g>
          )}
          {series.map((s, si) => {
            const color = SERIES[si] ?? INK.secondary;
            const end = lastIndex(s.values);
            const endValue = end >= 0 ? s.values[end] : null;
            return (
              <g key={s.name}>
                <path
                  d={path(s.values)}
                  fill="none"
                  stroke={color}
                  strokeWidth="2"
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
                {s.values.map((v, i) =>
                  v !== null && (x.length <= 24 || i === end) ? (
                    <circle
                      key={i}
                      cx={xAt(i)}
                      cy={yAt(v)}
                      r="4"
                      fill={color}
                      stroke={INK.surface}
                      strokeWidth="2"
                    />
                  ) : null,
                )}
                {endValue != null && (
                  <text
                    x={xAt(end) + 8}
                    y={yAt(endValue) + (si === 0 ? -6 : 12)}
                    fontSize="11"
                    fill={INK.secondary}
                  >
                    {s.name} {format(endValue)}
                  </text>
                )}
              </g>
            );
          })}
          {active !== null && (
            <line x1={xAt(active)} x2={xAt(active)} y1={PAD.top} y2={PAD.top + plotH} stroke={INK.axis} />
          )}
          <rect
            x={PAD.left}
            y={PAD.top}
            width={Math.max(0, plotW)}
            height={plotH}
            fill="transparent"
            onPointerMove={onMove}
            onPointerLeave={() => {
              setActive(null);
            }}
          />
        </svg>
        {active !== null && (
          <div
            role="status"
            className="pointer-events-none absolute top-1 z-10 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 text-[12px] shadow-sm"
            style={xAt(active) > width / 2 ? { right: width - xAt(active) + 10 } : { left: xAt(active) + 10 }}
          >
            <p className="mb-0.5 text-zinc-500">{x[active]}</p>
            {series.map((s, si) => (
              <p key={s.name} className="flex items-center gap-1.5">
                <svg width="10" height="4" aria-hidden>
                  <line x1="0" y1="2" x2="10" y2="2" stroke={SERIES[si] ?? INK.secondary} strokeWidth="2" />
                </svg>
                <span className="font-semibold text-zinc-900 tabular-nums">
                  {s.values[active] == null ? "–" : format(s.values[active])}
                </span>
                <span className="text-zinc-500">{s.name}</span>
              </p>
            ))}
          </div>
        )}
      </div>
    </ChartFrame>
  );
}
