/**
 * Chart colours (light mode; the app is light-only). Categorical slots in fixed order, never
 * cycled; validated with the dataviz palette checker (slot 2 is below 3:1 on white, so every
 * multi-series chart has a legend, end labels and a table view).
 */
export const SERIES = ["#257de0", "#f47230"] as const;
export const INK = {
  primary: "#191919",
  secondary: "#666666",
  grid: "#e7e7e7",
  axis: "#c2c2c2",
  surface: "#ffffff",
} as const;

/** Round an axis maximum up to a clean value (1, 2, 2.5 or 5 × 10^n). */
export function niceMax(value: number): number {
  if (!(value > 0)) return 1;
  const exp = 10 ** Math.floor(Math.log10(value));
  for (const step of [1, 2, 2.5, 5, 10]) {
    if (value <= step * exp) return step * exp;
  }
  return 10 * exp;
}

/** An axis maximum for counts, in whole-number steps: 4 → 0,1,2,3,4; 9 → 0,3,6,9,12. */
export function niceCountMax(value: number, count = 4): number {
  const step = Math.max(1, Math.ceil(niceMax(value / count)));
  return step * count;
}

export function ticks(max: number, count = 4): number[] {
  return Array.from({ length: count + 1 }, (_, i) => (max / count) * i);
}
