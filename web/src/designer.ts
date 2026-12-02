// Theme-Designer: Paletten, Verteilung von vier Farben auf drei Ebenen (60-30-10), Lesbarkeit, Export und Import.
// Reine Funktionen; die Ableitung des vollständigen Themes steckt in theme/ableitung.mjs.
import PALETTEN from "./theme/paletten.json";
import { SCHWARZ, WEISS, ableite, hex, istDunkel, kontrastHex, misch, rgb, type Ableitung } from "./theme/ableitung.mjs";

export type Ebene = "grund" | "karte" | "akzent";
export const EBENEN: Ebene[] = ["grund", "karte", "akzent"];
export type Farben = Record<Ebene, string>;
export interface Palette { id: string; name: string; farben: string[]; ebenen?: boolean; gruppe: string }
export interface Gruppe { id: string; paletten: Palette[] }

export const GRUPPEN: Gruppe[] = PALETTEN.gruppen.map((g) => ({ id: g.id, paletten: g.paletten.map((p) => ({ ...p, gruppe: g.id })) }));
export const ALLE_PALETTEN: Palette[] = GRUPPEN.flatMap((g) => g.paletten);
/** Farbfelder einer Gruppe (oder aller Gruppen), ohne Doppelte, in Palettenreihenfolge */
export function farbfelder(gruppe: string): string[] {
  const l = gruppe ? GRUPPEN.filter((g) => g.id === gruppe).flatMap((g) => g.paletten) : ALLE_PALETTEN;
  return [...new Set(l.flatMap((p) => p.farben.map((f) => f.toUpperCase())))];
}

export const HEX = /^#[0-9A-Fa-f]{6}$/;
/** Eingabe zu #RRGGBB (auch ohne # und mit drei Stellen), sonst null */
export function normHex(s: string): string | null {
  let t = s.trim().replace(/^#?/, "#");
  if (/^#[0-9A-Fa-f]{3}$/.test(t)) t = "#" + [...t.slice(1)].map((c) => c + c).join("");
  return HEX.test(t) ? t.toUpperCase() : null;
}

/** Sättigung als Buntheit (Abstand zwischen hellstem und dunkelstem Kanal, 0 bis 1) */
export const buntheit = (h: string) => { const c = rgb(h); return (Math.max(...c) - Math.min(...c)) / 255; };

/** Vier (oder drei) Farben auf die Ebenen verteilen: alle Zuordnungen bewerten, die beste zuerst.
 *  Bewertung: Kontrast Vordergrund gegen Hintergrund, Buntheit des Akzents, Lesbarkeit des Akzents auf beiden Flächen, ein ruhiger Hintergrund. */
export function verteilungen(p: Pick<Palette, "farben" | "ebenen">, anzahl = 4): Farben[] {
  const f = p.farben.map((x) => x.toUpperCase());
  const erste: Farben[] = p.ebenen ? [{ grund: f[0], karte: f[1], akzent: f[2] }] : [];
  const kand: { v: Farben; s: number }[] = [];
  for (let g = 0; g < f.length; g++) for (let k = 0; k < f.length; k++) for (let a = 0; a < f.length; a++) {
    if (g === k || g === a || k === a) continue;
    const v = { grund: f[g], karte: f[k], akzent: f[a] };
    const s = Math.min(kontrastHex(v.karte, v.grund), 10) / 10 * 3 + buntheit(v.akzent) * 2.5 - buntheit(v.grund) * 0.8
      + Math.min(kontrastHex(v.akzent, v.grund), 4.5) / 4.5 + Math.min(kontrastHex(v.akzent, v.karte), 3) / 3 * 0.5;
    kand.push({ v, s });
  }
  kand.sort((x, y) => y.s - x.s);
  const aus = [...erste];
  for (const { v } of kand) if (!aus.some((x) => x.grund === v.grund && x.karte === v.karte && x.akzent === v.akzent)) aus.push(v);
  return aus.slice(0, anzahl);
}
export const tausche = (f: Farben): Farben => ({ grund: f.karte, karte: f.grund, akzent: f.akzent });

/** Nächste Stufe derselben Farbe (Richtung Weiß oder Schwarz, Schritte wie in der Ableitung), die gegen die Fläche das Ziel erreicht; null, wenn keine.
 *  auch: zweite Fläche, gegen die die Farbe nicht schlechter werden soll (bis zu ihrem Ziel); gibt es so keine Stufe, gilt nur die erste Bedingung. */
export function lesbareStufe(farbe: string, gegen: string, ziel: number, auch?: [string, number]): string | null {
  if (kontrastHex(farbe, gegen) >= ziel) return farbe.toUpperCase();
  const c = rgb(farbe), pole = istDunkel(rgb(gegen)) ? [WEISS, SCHWARZ] : [SCHWARZ, WEISS];
  const zweit = auch ? Math.min(auch[1], kontrastHex(farbe, auch[0])) : 0;
  for (const streng of auch ? [true, false] : [false])
    for (const pol of pole) for (let p = 0.02; p <= 1.0001; p = Math.round((p + 0.02) * 100) / 100) {
      const x = hex(misch(c, pol, p));
      if (kontrastHex(x, gegen) >= ziel + 0.05 && (!streng || kontrastHex(x, auch![0]) >= zweit)) return x;
    }
  return null;
}

export type Ampel = "gut" | "angepasst" | "schlecht";
export interface Pruefung { id: "text" | "akzentText" | "rand"; ebene: Ebene; vorne: string; hinten: string; k: number; ziel: number; ampel: Ampel; vorschlag: string | null }
const ampel = (k: number, ziel: number, rot: number): Ampel => (k >= ziel ? "gut" : k >= rot ? "angepasst" : "schlecht");
/** Lesbarkeit der drei Kombinationen. „knapp“: die Ableitung gleicht es für Schrift selbst aus, die Farbe weicht dann ab; „zu schwach“: kaum sichtbar. */
export function pruefe(f: Farben): { pruefungen: Pruefung[]; erg: Ableitung } {
  const erg = ableite({ grund: f.grund, karte: f.karte, akzent: f.akzent });
  const p = (id: Pruefung["id"], ebene: Ebene, vorne: string, hinten: string, ziel: number, rot: number, auch?: [string, number]): Pruefung => {
    const k = kontrastHex(vorne, hinten);
    return { id, ebene, vorne, hinten, k, ziel, ampel: ampel(k, ziel, rot), vorschlag: k >= ziel ? null : lesbareStufe(vorne, hinten, ziel, auch) };
  };
  return { erg, pruefungen: [
    p("text", "karte", f.karte, f.grund, 4.5, 3),
    p("akzentText", "akzent", f.akzent, f.grund, 4.5, 1.5, [f.karte, 3]),   // der Akzent soll dabei auf dem Vordergrund nicht schwächer werden
    p("rand", "akzent", f.akzent, f.karte, 3, 1.5, [f.grund, 4.5]),       // und umgekehrt

  ] };
}

// ---------- Export und Import als kurzer Text (JSON) ----------
export const EXPORT_ART = "metr-theme";
export const exportText = (name: string, f: Farben) => JSON.stringify({ art: EXPORT_ART, version: 1, name, grund: f.grund, karte: f.karte, akzent: f.akzent });
export function importText(text: string): { name: string; farben: Farben } | null {
  try {
    const d = JSON.parse(text.trim());
    if (!d || typeof d !== "object") return null;
    const g = normHex(String(d.grund ?? "")), k = normHex(String(d.karte ?? "")), a = normHex(String(d.akzent ?? ""));
    if (!g || !k || !a) return null;
    const name = typeof d.name === "string" ? d.name.replace(/\s+/g, " ").trim().slice(0, 40) : "";
    return { name, farben: { grund: g, karte: k, akzent: a } };
  } catch { return null; }
}
/** Neue Kennung für ein eigenes Theme (eigen- und acht Zeichen a-z0-9) */
export function neueId(): string {
  const z = "abcdefghijklmnopqrstuvwxyz0123456789", b = crypto.getRandomValues(new Uint8Array(8));
  return "eigen-" + [...b].map((x) => z[x % z.length]).join("");
}
