// Produktname, Sprache und sichtbare Texte der Oberfläche an einer Stelle.
// Die Texte selbst stehen je Sprache in texte/de.ts und texte/en.ts (gleiche Schlüssel, der Typ erzwingt Vollständigkeit).
// Gegenstück im Backend: app/texte.py, im Paket: paket/produkt.env. Begriffe: glossar.md im Projektordner.
//
// Sprache: eigene Wahl dieses Browsers (Settings › Darstellung) vor dem Standard der Installation (METR_LANGUAGE in .env, kommt als
// data-sprache-standard im <html>-Tag und in /api/info) vor der Browser-Sprache; sonst Englisch. Umschalten ohne Neuladen:
// T und TEXTE sind Live-Bindungen (export let), useSprache() löst das neue Rendern aus.
import { useSyncExternalStore } from "react";
import { T_DE, TEXTE_DE, type Texte, type TexteUi } from "./texte/de";
import { T_EN, TEXTE_EN } from "./texte/en";

export const PRODUKT = { name: "metr", anzeige: "METR", lang: "Measurement, Evaluation, Tracking & Recording", logo: "M" } as const;

export type Sprache = "de" | "en";
export const SPRACHEN: readonly Sprache[] = ["de", "en"];
const WOERTER: Record<Sprache, { t: Texte; ui: TexteUi; locale: string }> = {
  de: { t: T_DE, ui: TEXTE_DE, locale: "de-DE" },
  en: { t: T_EN, ui: TEXTE_EN, locale: "en-US" },
};
export const SPRACH_SCHLUESSEL = "metr.sprache";   // eigene Wahl dieses Browsers (localStorage)

const gueltig = (s: unknown): s is Sprache => s === "de" || s === "en";
const ausTag = (tag: string | null | undefined): Sprache | null => { const s = (tag ?? "").trim().toLowerCase().slice(0, 2); return gueltig(s) ? s : null; };

let installation: Sprache | null = typeof document !== "undefined" ? ausTag(document.documentElement.getAttribute("data-sprache-standard")) : null;
const browserWahl = (): Sprache | null => { try { return ausTag(localStorage.getItem(SPRACH_SCHLUESSEL)); } catch { return null; } };
/** Erste unterstützte Sprache des Browsers, sonst Englisch. */
export const browserSprache = (): Sprache => {
  const liste = typeof navigator !== "undefined" ? (navigator.languages?.length ? navigator.languages : [navigator.language]) : [];
  for (const l of liste) { const s = ausTag(l); if (s) return s; }
  return "en";
};
/** Standard ohne eigene Wahl: Installation, sonst Browser-Sprache. */
export const standardSprache = (): Sprache => installation ?? browserSprache();
// Ohne localStorage (privates Fenster) gilt eine Wahl im Arbeitsspeicher bis zum Neuladen
let fluechtig: Sprache | null = null;
const wirksam = (): Sprache => browserWahl() ?? fluechtig ?? standardSprache();

let aktuell: Sprache = wirksam();
export let T: Texte = WOERTER[aktuell].t;
export let TEXTE: TexteUi = WOERTER[aktuell].ui;
const hoerer = new Set<() => void>();

function anwenden() {
  const s = wirksam();
  if (typeof document !== "undefined") document.documentElement.lang = s;
  if (s === aktuell) return;
  aktuell = s; T = WOERTER[s].t; TEXTE = WOERTER[s].ui;
  for (const f of hoerer) f();
}
anwenden();

export const sprache = (): Sprache => aktuell;
/** Locale für Intl (de-DE oder en-US). */
export const locale = (): string => WOERTER[aktuell].locale;
/** Eigene Wahl dieses Browsers oder null (= wie die Installation). */
export const eigeneSprache = (): Sprache | null => browserWahl() ?? fluechtig;
export const installationsSprache = (): Sprache | null => installation;
/** Eigene Wahl setzen (null = wie die Installation); wirkt sofort, ohne Neuladen. */
export function setzeSprache(s: Sprache | null) {
  try { if (s) localStorage.setItem(SPRACH_SCHLUESSEL, s); else localStorage.removeItem(SPRACH_SCHLUESSEL); } catch { /* fluechtig gilt */ }
  fluechtig = s;
  anwenden();
}
/** Standard der Installation aus /api/info (leer = Browser-Sprache). */
export function setzeInstallationsSprache(s: string | null | undefined) {
  installation = ausTag(s);
  anwenden();
}
const abo = (f: () => void) => { hoerer.add(f); return () => { hoerer.delete(f); }; };
/** Aktuelle Sprache als React-Wert; Komponenten mit eigenem Zwischenstand (Diagramme) nehmen sie in ihre Abhängigkeiten. */
export const useSprache = (): Sprache => useSyncExternalStore(abo, sprache, sprache);
