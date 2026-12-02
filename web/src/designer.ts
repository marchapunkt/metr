// Theme designer: palettes, distribution of four colors across three levels (60-30-10), legibility, export and import.
// Pure functions; the derivation of the complete theme lives in theme/derivation.mjs.
import PALETTES from "./theme/palettes.json";
import { BLACK, WHITE, derive, hex, isDark, contrastHex, mix, rgb, type Derivation } from "./theme/derivation.mjs";

export type Level = "base" | "card" | "accent";
export const LAYERS: Level[] = ["base", "card", "accent"];
export type Colors = Record<Level, string>;
export interface Palette { id: string; name: string; colors: string[]; layers?: boolean; group: string }
export interface Group { id: string; palettes: Palette[] }

export const GROUPS: Group[] = PALETTES.groups.map((g) => ({ id: g.id, palettes: g.palettes.map((p) => ({ ...p, group: g.id })) }));
export const ALL_PALETTES: Palette[] = GROUPS.flatMap((g) => g.palettes);
/** Color swatches of a group (or of all groups), without duplicates, in palette order */
export function colorSwatches(group: string): string[] {
  const l = group ? GROUPS.filter((g) => g.id === group).flatMap((g) => g.palettes) : ALL_PALETTES;
  return [...new Set(l.flatMap((p) => p.colors.map((f) => f.toUpperCase())))];
}

export const HEX = /^#[0-9A-Fa-f]{6}$/;
/** Input to #RRGGBB (also without # and with three digits), otherwise null */
export function normHex(s: string): string | null {
  let t = s.trim().replace(/^#?/, "#");
  if (/^#[0-9A-Fa-f]{3}$/.test(t)) t = "#" + [...t.slice(1)].map((c) => c + c).join("");
  return HEX.test(t) ? t.toUpperCase() : null;
}

/** Saturation as chroma (difference between the lightest and darkest channel, 0 to 1) */
export const chroma = (h: string) => { const c = rgb(h); return (Math.max(...c) - Math.min(...c)) / 255; };

/** Distribute four (or three) colors across the levels: score all assignments, best first.
 *  Scoring: contrast foreground against background, chroma of the accent, legibility of the accent on both surfaces, a calm background. */
export function distributions(p: Pick<Palette, "colors" | "layers">, count = 4): Colors[] {
  const f = p.colors.map((x) => x.toUpperCase());
  const first: Colors[] = p.layers ? [{ base: f[0], card: f[1], accent: f[2] }] : [];
  const candidates: { v: Colors; s: number }[] = [];
  for (let g = 0; g < f.length; g++) for (let k = 0; k < f.length; k++) for (let a = 0; a < f.length; a++) {
    if (g === k || g === a || k === a) continue;
    const v = { base: f[g], card: f[k], accent: f[a] };
    const s = Math.min(contrastHex(v.card, v.base), 10) / 10 * 3 + chroma(v.accent) * 2.5 - chroma(v.base) * 0.8
      + Math.min(contrastHex(v.accent, v.base), 4.5) / 4.5 + Math.min(contrastHex(v.accent, v.card), 3) / 3 * 0.5;
    candidates.push({ v, s });
  }
  candidates.sort((x, y) => y.s - x.s);
  const off = [...first];
  for (const { v } of candidates) if (!off.some((x) => x.base === v.base && x.card === v.card && x.accent === v.accent)) off.push(v);
  return off.slice(0, count);
}
export const swap = (f: Colors): Colors => ({ base: f.card, card: f.base, accent: f.accent });

/** Next step of the same color (toward white or black, steps as in the derivation) that reaches the target against the surface; null if none.
 *  also: second surface against which the color must not get worse (up to its target); if no step satisfies this, only the first condition applies. */
export function legibleLevel(color: string, against: string, target: number, extra?: [string, number]): string | null {
  if (contrastHex(color, against) >= target) return color.toUpperCase();
  const c = rgb(color), poles = isDark(rgb(against)) ? [WHITE, BLACK] : [BLACK, WHITE];
  const second = extra ? Math.min(extra[1], contrastHex(color, extra[0])) : 0;
  for (const strict of extra ? [true, false] : [false])
    for (const pole of poles) for (let p = 0.02; p <= 1.0001; p = Math.round((p + 0.02) * 100) / 100) {
      const x = hex(mix(c, pole, p));
      if (contrastHex(x, against) >= target + 0.05 && (!strict || contrastHex(x, extra![0]) >= second)) return x;
    }
  return null;
}

export type Rating = "good" | "adjusted" | "poor";
export interface CheckResult { id: "text" | "accentTextCheck" | "edge"; level: Level; front: string; back: string; k: number; target: number; rating: Rating; suggestion: string | null }
const rating = (k: number, target: number, red: number): Rating => (k >= target ? "good" : k >= red ? "adjusted" : "poor");
/** Legibility of the three combinations. "borderline": the derivation compensates for text itself, so the color then deviates; "too weak": barely visible. */
export function check(f: Colors): { checks: CheckResult[]; erg: Derivation } {
  const erg = derive({ base: f.base, card: f.card, accent: f.accent });
  const p = (id: CheckResult["id"], level: Level, front: string, back: string, target: number, red: number, extra?: [string, number]): CheckResult => {
    const k = contrastHex(front, back);
    return { id, level, front, back, k, target, rating: rating(k, target, red), suggestion: k >= target ? null : legibleLevel(front, back, target, extra) };
  };
  return { erg, checks: [
    p("text", "card", f.card, f.base, 4.5, 3),
    p("accentTextCheck", "accent", f.accent, f.base, 4.5, 1.5, [f.card, 3]),   // the accent must not get weaker on the foreground
    p("edge", "accent", f.accent, f.card, 3, 1.5, [f.base, 4.5]),       // and vice versa

  ] };
}

// ---------- Export and import as short text (JSON) ----------
export const EXPORT_KIND = "metr-theme";
export const exportText = (name: string, f: Colors) => JSON.stringify({ kind: EXPORT_KIND, version: 1, name, base: f.base, card: f.card, accent: f.accent });
export function importText(text: string): { name: string; colors: Colors } | null {
  try {
    const d = JSON.parse(text.trim());
    if (!d || typeof d !== "object") return null;
    const g = normHex(String(d.base ?? "")), k = normHex(String(d.card ?? "")), a = normHex(String(d.accent ?? ""));
    if (!g || !k || !a) return null;
    const name = typeof d.name === "string" ? d.name.replace(/\s+/g, " ").trim().slice(0, 40) : "";
    return { name, colors: { base: g, card: k, accent: a } };
  } catch { return null; }
}
/** New ID for a custom theme (custom- plus eight characters a-z0-9) */
export function newId(): string {
  const z = "abcdefghijklmnopqrstuvwxyz0123456789", b = crypto.getRandomValues(new Uint8Array(8));
  return "custom-" + [...b].map((x) => z[x % z.length]).join("");
}
