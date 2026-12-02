// Tokens liegen teils in OKLCH vor; ECharts versteht nur klassische Formate. Ein 1-Pixel-Canvas wandelt jede CSS-Farbe in sRGB um.
let ctx: CanvasRenderingContext2D | null = null;
const cache = new Map<string, string>();
/** CSS-Farbe oder var(--x) -> rgba(); el: Element, dessen Fläche gilt (Karten haben eigene Text- und Randfarben). */
export function aufloesen(wert: string, el: Element = document.documentElement): string {
  const roh = wert.startsWith("var(") ? getComputedStyle(el).getPropertyValue(wert.slice(4, -1).trim()).trim() : wert;
  const treffer = cache.get(roh); if (treffer) return treffer;
  ctx ??= document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  if (!ctx) return "#888888";
  ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = "#000"; ctx.fillStyle = roh; ctx.fillRect(0, 0, 1, 1);
  const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
  const out = `rgba(${r},${g},${b},${(a / 255).toFixed(3)})`;
  cache.set(roh, out); return out;
}

/** Feste Palette der Linienfarben (nicht Teil des Themes). Gleiche Liste wie app/farben.py.
 *  Die ersten acht sind die ursprünglichen Serienfarben (Stand vor den Themes), die letzten vier dunkle Ergänzungen. */
export const LINIEN = [
  { id: "blau", hex: "#7db4ff", name: "Blau" }, { id: "orange", hex: "#ffa45c", name: "Orange" },
  { id: "gruen", hex: "#4fe39a", name: "Grün" }, { id: "rosa", hex: "#ff7a93", name: "Rosa" },
  { id: "violett", hex: "#c995ff", name: "Violett" }, { id: "gelb", hex: "#ffd35a", name: "Gelb" },
  { id: "tuerkis", hex: "#4fd8e8", name: "Türkis" }, { id: "oliv", hex: "#b9c76b", name: "Oliv" },
  { id: "dunkelblau", hex: "#1d4ed8", name: "Dunkelblau" }, { id: "dunkelrot", hex: "#b42318", name: "Dunkelrot" },
  { id: "dunkelgruen", hex: "#13703a", name: "Dunkelgrün" }, { id: "dunkelviolett", hex: "#6d28d9", name: "Dunkelviolett" },
] as const;
/** Automatische Belegung in einer Kachel (gespeichert wie bisher als var(--diagramm-N), N = Reihenfolge). */
export const PALETTE = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `var(--diagramm-${n})`);

/** Farbe einer Linie: die Farbe der Reihe (überall gleich), sonst die automatische Farbe der Kachel aus der festen Palette. */
export function linienFarbe(kachelFarbe: string, reiheFarbe?: string | null): string {
  if (reiheFarbe) return reiheFarbe;
  const m = /^var\(--diagramm-(\d+)\)$/.exec(kachelFarbe);
  return m ? LINIEN[(+m[1] - 1) % 8].hex : kachelFarbe;
}

const kanal = (c: number) => { c /= 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; };
const rgbVon = (f: string): number[] => {
  const h = /^#([0-9a-f]{6})$/i.exec(f); if (h) return [0, 2, 4].map((i) => parseInt(h[1].slice(i, i + 2), 16));
  const m = /rgba?\(([^)]+)\)/.exec(f); return m ? m[1].split(",").slice(0, 3).map((x) => +x) : [128, 128, 128];
};
const leucht = (f: string) => { const [r, g, b] = rgbVon(f).map(kanal); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
/** Kontrast nach WCAG zwischen zwei Farben (Hex oder rgb/rgba). */
export function kontrast(a: string, b: string): number { const [x, y] = [leucht(a), leucht(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }
/** Mischfarben der Glas-Karten (30 %), auf denen Diagramme liegen: hellste und dunkelste Stelle von Karte und Dialog; gelesen am Element, damit das Theme stimmt. */
export const kartenFlaechen = (el: Element) => [1, 2, 3].map((n) => `--flaeche-pruef-${n}`).filter((v) => getComputedStyle(el).getPropertyValue(v).trim()).map((v) => aufloesen(`var(${v})`, el));
