// CSV-Export: Trenn- und Dezimalzeichen je Browser wählbar (Settings › Darstellung), Standard nach Sprache
// (de: Semikolon und Komma, en: Komma und Punkt). Der Server baut die Datei (/api/export.csv, Parameter trenner und dezimal).
import { sprache, type Sprache } from "./texte";

export type Trenner = "semikolon" | "komma" | "tab";
export type Dezimal = "komma" | "punkt";
export const TRENNER: Trenner[] = ["semikolon", "komma", "tab"];
export const DEZIMAL: Dezimal[] = ["komma", "punkt"];
const SCHLUESSEL = "metr.csv";

export const csvStandard = (s: Sprache = sprache()): { trenner: Trenner; dezimal: Dezimal } =>
  s === "de" ? { trenner: "semikolon", dezimal: "komma" } : { trenner: "komma", dezimal: "punkt" };

/** Eigene Wahl dieses Browsers; ein leeres Feld folgt dem Standard der Sprache. */
export function csvWahl(): { trenner: Trenner | null; dezimal: Dezimal | null } {
  try {
    const x = JSON.parse(localStorage.getItem(SCHLUESSEL) ?? "{}") as { trenner?: unknown; dezimal?: unknown };
    return {
      trenner: TRENNER.includes(x.trenner as Trenner) ? (x.trenner as Trenner) : null,
      dezimal: DEZIMAL.includes(x.dezimal as Dezimal) ? (x.dezimal as Dezimal) : null,
    };
  } catch { return { trenner: null, dezimal: null }; }
}
export function setzeCsvWahl(w: { trenner: Trenner | null; dezimal: Dezimal | null }) {
  try {
    if (!w.trenner && !w.dezimal) localStorage.removeItem(SCHLUESSEL);
    else localStorage.setItem(SCHLUESSEL, JSON.stringify(w));
  } catch { /* ohne Speicher gilt der Standard */ }
}
/** Wirksames Format für den nächsten Export. */
export function csvFormat(): { trenner: Trenner; dezimal: Dezimal } {
  const w = csvWahl(), s = csvStandard();
  return { trenner: w.trenner ?? s.trenner, dezimal: w.dezimal ?? s.dezimal };
}
