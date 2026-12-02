// Tokens are partly in OKLCH; ECharts understands only classic formats. A 1-pixel canvas converts every CSS color to sRGB.
let ctx: CanvasRenderingContext2D | null = null;
const cache = new Map<string, string>();
/** CSS color or var(--x) -> rgba(); el: element whose surface applies (cards have their own text and border colors). */
export function resolve(value: string, el: Element = document.documentElement): string {
  const raw = value.startsWith("var(") ? getComputedStyle(el).getPropertyValue(value.slice(4, -1).trim()).trim() : value;
  const hit = cache.get(raw); if (hit) return hit;
  ctx ??= document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  if (!ctx) return "#888888";
  ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = "#000"; ctx.fillStyle = raw; ctx.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
  const out = `rgba(${r},${g},${b},${(a / 255).toFixed(3)})`;
  cache.set(raw, out); return out;
}

/** Fixed palette of line colors (not part of the theme). Same list as app/colors.py.
 *  The first eight are the original series colors (state before the themes), the last four dark additions. */
export const LINES = [
  { id: "blue", hex: "#7db4ff", name: "Blau" }, { id: "orange", hex: "#ffa45c", name: "Orange" },
  { id: "green", hex: "#4fe39a", name: "Grün" }, { id: "pink", hex: "#ff7a93", name: "Rosa" },
  { id: "violet", hex: "#c995ff", name: "Violett" }, { id: "yellow", hex: "#ffd35a", name: "Gelb" },
  { id: "turquoise", hex: "#4fd8e8", name: "Türkis" }, { id: "olive", hex: "#b9c76b", name: "Oliv" },
  { id: "darkblue", hex: "#1d4ed8", name: "Dunkelblau" }, { id: "darkred", hex: "#b42318", name: "Dunkelrot" },
  { id: "darkgreen", hex: "#13703a", name: "Dunkelgrün" }, { id: "darkviolet", hex: "#6d28d9", name: "Dunkelviolett" },
] as const;
/** Automatic assignment in a tile (stored as var(--chart-N), N = order; dashboards from before 12/2026 still hold var(--diagramm-N)). */
export const PALETTE = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `var(--chart-${n})`);

/** Color of a line: the color of the series (the same everywhere), otherwise the automatic color of the tile from the fixed palette. */
export function lineColor(tileColor: string, seriesColor?: string | null): string {
  if (seriesColor) return seriesColor;
  const m = /^var\(--(?:chart|diagramm)-(\d+)\)$/.exec(tileColor);
  return m ? LINES[(+m[1] - 1) % 8].hex : tileColor;
}

const channel = (c: number) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
const rgbFrom = (f: string): number[] => {
  const h = /^#([0-9a-f]{6})$/i.exec(f); if (h) return [0, 2, 4].map((i) => parseInt(h[1].slice(i, i + 2), 16));
  const m = /rgba?\(([^)]+)\)/.exec(f); return m ? m[1].split(",").slice(0, 3).map((x) => +x) : [128, 128, 128];
};
const luminance = (f: string) => { const [r, g, b] = rgbFrom(f).map(channel); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
/** Contrast per WCAG between two colors (hex or rgb/rgba). */
export function contrast(a: string, b: string): number { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }
/** Blend colors of the glass cards (30 %) that charts sit on: lightest and darkest spot of card and dialog; read on the element so the theme is right. */
export const cardSurfaces = (el: Element) => [1, 2, 3].map((n) => `--surface-check-${n}`).filter((v) => getComputedStyle(el).getPropertyValue(v).trim()).map((v) => resolve(`var(${v})`, el));
