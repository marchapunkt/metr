import { useSyncExternalStore } from "react";
import { ableite, setzeEigenesTheme, themeCss, type Eingabe } from "./theme/ableitung.mjs";

export const THEMES = ["tahini", "anthrazit", "pomelo", "chocolate", "cherry", "ivory"] as const;
export type FestesTheme = (typeof THEMES)[number];
/** Id eines festen Themes oder eines eigenen (eigen-…, aus dem Theme-Designer) */
export type ThemeId = string;
export const STANDARD_THEME: FestesTheme = "tahini";
export const SCHLUESSEL = "metr.theme";   // gleiche Zeichenfolge steht im Skript in index.html (Theme vor dem ersten Rendern)
export const CSS_SCHLUESSEL = "metr.eigen.css";   // CSS des gewählten eigenen Themes für das Skript in index.html (kein Flackern)
export const VORSCHAU_ID = "eigen-vorschau";   // Live-Vorschau im Designer, nie gespeichert

export const STILE = ["offen", "glas", "kacheln"] as const;   // Offen: keine Kartenflächen (Standard); Glas: transparente Karten über dem Hintergrund; Kacheln: Kacheln in der Hintergrundfarbe mit feinem Rand
export type StilId = (typeof STILE)[number];
export const STANDARD_STIL: StilId = "offen";
export const STIL_SCHLUESSEL = "metr.stil";   // gleiche Zeichenfolge steht im Skript in index.html
const stilGueltig = (t: unknown): t is StilId => typeof t === "string" && (STILE as readonly string[]).includes(t);
/** Wirkung: Licht, Tiefe und Charakter über Theme und Stil (Attribut data-wirkung; Werte im Designsystem stil/tiefe.css, Regeln in tiefe.css).
 *  flach = ohne Zusatz (Aussehen vor dem 02.12.2026). Standard der Installation: Messgerät. Gleiche Liste in app/api/system.py (WIRKUNGEN). */
export const WIRKUNGEN = ["flach", "ebenen", "material", "messgeraet"] as const;
export type WirkungId = (typeof WIRKUNGEN)[number];
export const STANDARD_WIRKUNG: WirkungId = "messgeraet";
export const WIRKUNG_SCHLUESSEL = "metr.wirkung";   // gleiche Zeichenfolge steht im Skript in index.html
export const wirkungGueltig = (t: unknown): t is WirkungId => typeof t === "string" && (WIRKUNGEN as readonly string[]).includes(t);

/** Eigenes Theme: drei Farben nach 60-30-10 (Hintergrund, Vordergrund, Akzent), gespeichert auf dem Server. */
export interface EigenesTheme { id: string; name: string; grund: string; karte: string; akzent: string }
export const istFest = (t: unknown): t is FestesTheme => typeof t === "string" && (THEMES as readonly string[]).includes(t);

// Eigene Themes: zuerst aus dem JSON, das der Server in index.html einbettet, danach aus /api/darstellung
let eigene: EigenesTheme[] = (() => {
  try { const el = document.getElementById("metr-eigene-themes"); return el ? (JSON.parse(el.textContent || "[]") as EigenesTheme[]) : []; } catch { return []; }
})();
let vorschauStand = 0;   // zählt jede Änderung der Vorschau, damit Diagramme neu zeichnen
const gueltig = (t: unknown): t is ThemeId => istFest(t) || (typeof t === "string" && eigene.some((e) => e.id === t));
const hoerer = new Set<() => void>();

const melden = () => hoerer.forEach((h) => h());
const abo = (h: () => void) => { hoerer.add(h); return () => { hoerer.delete(h); }; };

export const eigeneThemes = (): EigenesTheme[] => eigene;
export const eigenesTheme = (id: string): EigenesTheme | undefined => eigene.find((e) => e.id === id);
const eingabe = (e: Pick<EigenesTheme, "grund" | "karte" | "akzent">): Eingabe => ({ grund: e.grund, karte: e.karte, akzent: e.akzent });
/** CSS eines eigenen Themes (Ableitung im Browser; gleiches Ergebnis wie der Server es einbettet). */
export const eigenesCss = (id: string, e: Pick<EigenesTheme, "grund" | "karte" | "akzent">): string => themeCss(id, ableite(eingabe(e)), { glasAusBasis: true, tiefe: true });

function cssAktivSetzen(id: string | null): void {
  let el = document.getElementById("metr-eigen-aktiv");
  const t = id ? eigenesTheme(id) : undefined;
  if (!t) { el?.remove(); return; }
  if (!el) { el = document.createElement("style"); el.id = "metr-eigen-aktiv"; document.head.appendChild(el); }
  el.textContent = eigenesCss(t.id, t);
}
function cssMerken(id: string): void {
  try {
    const t = eigenesTheme(id);
    if (t) localStorage.setItem(CSS_SCHLUESSEL, eigenesCss(t.id, t)); else localStorage.removeItem(CSS_SCHLUESSEL);
  } catch { /* Speicher gesperrt */ }
}

export function aktuellesTheme(): ThemeId {
  const t = document.documentElement.getAttribute("data-theme");
  return t === VORSCHAU_ID || gueltig(t) ? (t as string) : STANDARD_THEME;
}
/** Standard der Installation: der Server schreibt ihn beim Ausliefern von index.html ins <html>-Tag (data-theme-standard). */
export function installationsStandard(): ThemeId {
  const t = document.documentElement.getAttribute("data-theme-standard");
  return gueltig(t) ? t : STANDARD_THEME;
}
export function aktuellerStil(): StilId {
  const t = document.documentElement.getAttribute("data-stil");
  return stilGueltig(t) ? t : STANDARD_STIL;
}
export function installationsStil(): StilId {
  const t = document.documentElement.getAttribute("data-stil-standard");
  return stilGueltig(t) ? t : STANDARD_STIL;
}
export function browserStil(): StilId | null {
  try { const t = localStorage.getItem(STIL_SCHLUESSEL); return stilGueltig(t) ? t : null; } catch { return null; }
}
export function setzeStil(s: StilId): void {
  document.documentElement.setAttribute("data-stil", s);
  try { localStorage.setItem(STIL_SCHLUESSEL, s); } catch { /* Speicher gesperrt */ }
  melden();
}
export function setzeInstallationsStil(s: unknown): void {
  if (!stilGueltig(s)) return;
  document.documentElement.setAttribute("data-stil-standard", s);
  if (!browserStil()) document.documentElement.setAttribute("data-stil", s);
  melden();
}
export function aktuelleWirkung(): WirkungId {
  const t = document.documentElement.getAttribute("data-wirkung");
  return wirkungGueltig(t) ? t : STANDARD_WIRKUNG;
}
export function installationsWirkung(): WirkungId {
  const t = document.documentElement.getAttribute("data-wirkung-standard");
  return wirkungGueltig(t) ? t : STANDARD_WIRKUNG;
}
export function browserWirkung(): WirkungId | null {
  try { const t = localStorage.getItem(WIRKUNG_SCHLUESSEL); return wirkungGueltig(t) ? t : null; } catch { return null; }
}
export function setzeWirkung(w: WirkungId): void {
  if (!wirkungGueltig(w)) return;
  document.documentElement.setAttribute("data-wirkung", w);
  try { localStorage.setItem(WIRKUNG_SCHLUESSEL, w); } catch { /* Speicher gesperrt */ }
  melden();
}
export function setzeInstallationsWirkung(w: unknown): void {
  if (!wirkungGueltig(w)) return;
  document.documentElement.setAttribute("data-wirkung-standard", w);
  if (!browserWirkung()) document.documentElement.setAttribute("data-wirkung", w);
  melden();
}
/** Eigene Wahl dieses Browsers oder null; sie hat Vorrang vor dem Standard der Installation. */
export function browserWahl(): ThemeId | null {
  try { const t = localStorage.getItem(SCHLUESSEL); return gueltig(t) ? t : null; } catch { return null; }
}
/** Theme anzeigen (ohne zu speichern): bei eigenen Themes das CSS ableiten und anhängen. */
function zeige(t: ThemeId): void {
  cssAktivSetzen(istFest(t) ? null : t);
  document.documentElement.setAttribute("data-theme", t);
}
export function setzeTheme(t: ThemeId): void {
  if (!gueltig(t)) return;
  zeige(t);
  try { localStorage.setItem(SCHLUESSEL, t); } catch { /* Speicher gesperrt: Wahl gilt nur bis zum Neuladen */ }
  if (!istFest(t)) cssMerken(t);
  melden();
}
/** Theme nach Wahl des Browsers oder Standard der Installation (nach der Vorschau im Designer oder nach dem Löschen). */
export function themeWiederherstellen(): void {
  document.getElementById("metr-eigenes-theme")?.remove();
  zeige(browserWahl() ?? installationsStandard());
  melden();
}
/** Eigene Wahl entfernen: ab jetzt gilt der Standard der Installation. */
export function browserWahlLoeschen(): void {
  try { localStorage.removeItem(SCHLUESSEL); localStorage.removeItem(STIL_SCHLUESSEL); localStorage.removeItem(WIRKUNG_SCHLUESSEL); localStorage.removeItem(CSS_SCHLUESSEL); } catch { /* nichts gespeichert */ }
  zeige(installationsStandard());
  document.documentElement.setAttribute("data-stil", installationsStil());
  document.documentElement.setAttribute("data-wirkung", installationsWirkung());
  melden();
}
/** Neuer Standard der Installation (nach dem Speichern oder aus /api/info); ohne eigene Wahl wechselt das Theme mit. */
export function setzeInstallationsStandard(t: unknown): void {
  if (!gueltig(t)) return;
  document.documentElement.setAttribute("data-theme-standard", t);
  if (!browserWahl() && aktuellesTheme() !== VORSCHAU_ID) zeige(t);
  melden();
}
/** Liste der eigenen Themes vom Server übernehmen. Ein gelöschtes, gewähltes Theme fällt auf den Standard zurück. */
export function setzeEigene(liste: EigenesTheme[]): void {
  eigene = liste;
  document.documentElement.setAttribute("data-themes-eigen", liste.map((e) => e.id).join(" "));
  try { const w = localStorage.getItem(SCHLUESSEL); if (w && !istFest(w) && !gueltig(w)) { localStorage.removeItem(SCHLUESSEL); localStorage.removeItem(CSS_SCHLUESSEL); } } catch { /* ok */ }
  const std = document.documentElement.getAttribute("data-theme-standard");
  if (std && !gueltig(std)) document.documentElement.setAttribute("data-theme-standard", STANDARD_THEME);
  const akt = document.documentElement.getAttribute("data-theme");
  if (akt !== VORSCHAU_ID) { const t = browserWahl() ?? installationsStandard(); zeige(t); if (!istFest(t) && browserWahl() === t) cssMerken(t); }
  melden();
}
/** App-Start: ein gewähltes eigenes Theme frisch ableiten (das zwischengespeicherte CSS kann von einer älteren Ableitung stammen). */
export function eigenesThemeStarten(): void {
  const t = aktuellesTheme();
  if (!istFest(t) && t !== VORSCHAU_ID) { zeige(t); if (browserWahl() === t) cssMerken(t); }
}
/** Live-Vorschau im Designer: setzt die Farben sofort auf der ganzen Oberfläche, ohne die Wahl zu speichern. */
export function zeigeVorschau(e: Pick<EigenesTheme, "grund" | "karte" | "akzent">) {
  const erg = setzeEigenesTheme(VORSCHAU_ID, eingabe(e), undefined, { glasAusBasis: true, tiefe: true });
  vorschauStand++;
  melden();
  return erg;
}
/** Theme und Stil als React-Wert (Zeichenfolge "theme|stil|n"); Diagramme lesen Farben beim Rendern und brauchen den Wechsel als Auslöser. */
export function useTheme(): string {
  return useSyncExternalStore(abo, () => `${aktuellesTheme()}|${aktuellerStil()}|${aktuellesTheme() === VORSCHAU_ID ? vorschauStand : 0}`);
}
/** Theme, Standard der Installation und eigene Wahl zusammen (für die Seite Darstellung). */
export function useDarstellung(): { aktiv: ThemeId; standard: ThemeId; eigen: ThemeId | null; stil: StilId; stilStandard: StilId; stilEigen: StilId | null;
  wirkung: WirkungId; wirkungStandard: WirkungId; wirkungEigen: WirkungId | null; eigene: EigenesTheme[] } {
  const k = useSyncExternalStore(abo, () => `${aktuellesTheme()}|${installationsStandard()}|${browserWahl() ?? ""}|${aktuellerStil()}|${installationsStil()}|${browserStil() ?? ""}|${aktuelleWirkung()}|${installationsWirkung()}|${browserWirkung() ?? ""}`);
  const liste = useSyncExternalStore(abo, () => eigene);
  const [aktiv, standard, eigen, stil, stilStandard, stilEigen, wirkung, wirkungStandard, wirkungEigen] = k.split("|");
  return { aktiv, standard, eigen: eigen || null, stil: stil as StilId, stilStandard: stilStandard as StilId, stilEigen: (stilEigen || null) as StilId | null,
    wirkung: wirkung as WirkungId, wirkungStandard: wirkungStandard as WirkungId, wirkungEigen: (wirkungEigen || null) as WirkungId | null, eigene: liste };
}
