// Zeitzone der Installation (aus /api/info, Standard Europe/Berlin); setzeZeitzone() vor dem ersten Rendern.
// Alle Formate nach der Sprache der Oberfläche über Intl (de-DE: 01.12.2026 14:30, 21,5; en-US: Dec 1, 2026, 2:30 PM, 21.5).
import { setzeFensterZeitzone } from "./fenster";
import { locale, T } from "./texte";
let TZ = "Europe/Berlin";
const formate = (l: string) => {
  const de = l.startsWith("de");
  return {
    fZeit: new Intl.DateTimeFormat(l, { timeZone: TZ, hour: de ? "2-digit" : "numeric", minute: "2-digit", second: "2-digit", hour12: de ? false : undefined }),
    fKurz: new Intl.DateTimeFormat(l, { timeZone: TZ, hour: de ? "2-digit" : "numeric", minute: "2-digit", hour12: de ? false : undefined }),
    fDatum: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" } : { timeZone: TZ, month: "short", day: "numeric", year: "numeric" }),
    fTagKurz: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, day: "2-digit", month: "2-digit" } : { timeZone: TZ, month: "short", day: "numeric" }),
    fMonat: new Intl.DateTimeFormat(l, { timeZone: TZ, month: "short", year: "numeric" }),
    fMonatLang: new Intl.DateTimeFormat(l, { timeZone: TZ, month: "long", year: "numeric" }),
    fJahr: new Intl.DateTimeFormat(l, { timeZone: TZ, year: "numeric" }),
    fStunde: new Intl.DateTimeFormat("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
    fWochentag: new Intl.DateTimeFormat(l, de ? { timeZone: TZ, weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" } : { timeZone: TZ, weekday: "short", month: "short", day: "numeric", year: "numeric" }),
  };
};
let stand = "", F = formate("de-DE");
/** Formate der aktuellen Sprache und Zeitzone (neu gebaut, wenn sich eine von beiden ändert). */
const f = () => { const k = `${locale()}|${TZ}`; if (k !== stand) { F = formate(locale()); stand = k; } return F; };
export function setzeZeitzone(tz: string) {
  try { new Intl.DateTimeFormat("de-DE", { timeZone: tz }); } catch { return; }
  TZ = tz; stand = "";
  setzeFensterZeitzone(tz);
}
export const zeitzone = () => TZ;
/** Lesbarer Name für Hinweise („Berliner Zeit“), sonst der IANA-Name der Zeitzone. */
export const zeitzoneName = () => (TZ === "Europe/Berlin" ? T.a.zeitzoneBerlin : T.a.zeitzone(TZ));
/** Alle Anzeigen in der Zeitzone der Installation (Standard Europe/Berlin); intern sind Millisekunden seit Epoche (UTC) erlaubt. */
export const zeit = (ms: number) => f().fZeit.format(ms);
export const zeitKurz = (ms: number) => f().fKurz.format(ms);
export const datum = (ms: number) => f().fDatum.format(ms);
export const datumZeit = (ms: number) => (locale().startsWith("de") ? `${f().fDatum.format(ms)} ${f().fZeit.format(ms)}` : `${f().fDatum.format(ms)}, ${f().fZeit.format(ms)}`);
/** Beschriftung der Zeitachse nach sichtbarer Spanne: Uhrzeit, Datum mit Uhrzeit, Datum, Monat. */
/** Minuten seit Mitternacht in der Zeitzone der Installation. */
const minuten = (ms: number) => { const [h, m] = f().fStunde.format(ms).split(":").map(Number); return h * 60 + m; };
export const achsenZeit = (ms: number, spanne: number) => {
  const { fMonat, fTagKurz, fKurz } = f();
  if (spanne > 150 * 86400e3) return fMonat.format(ms);
  if (spanne > 8 * 86400e3) return fTagKurz.format(ms);
  // Mehrere Tage: Tagesgrenzen nur mit Datum (nicht „00:00“ oder „12:00 AM“); bis drei Stunden Abstand gilt als Tagesgrenze,
  // weil die Achse ihre Marken in der Zeitzone des Browsers setzt (weicht sie von der Installation ab, liegt die Marke etwas daneben)
  if (spanne > 36 * 3600e3) {
    const min = minuten(ms);
    if (min <= 180) return fTagKurz.format(ms);
    if (min >= 1260) return fTagKurz.format(ms + (1440 - min) * 60e3);   // kurz vor Mitternacht: Datum des beginnenden Tages
    return `${fTagKurz.format(ms)} ${fKurz.format(ms)}`;
  }
  return fKurz.format(ms);
};
export const monatJahr = (ms: number) => f().fMonatLang.format(ms);
export const jahr = (ms: number) => f().fJahr.format(ms);
export const wochentagDatum = (ms: number) => f().fWochentag.format(ms);
export const csvZeit = (ms: number) => {
  const p = Object.fromEntries(new Intl.DateTimeFormat("sv-SE", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).formatToParts(ms).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}:${p.second}`;
};
const fZahl = (n: number, d: number) => new Intl.NumberFormat(locale(), { minimumFractionDigits: d, maximumFractionDigits: d }).format(n).replace("-", "−");
export const zahl = (n: number, d = 1) => fZahl(n, d);
/** Zahl mit bis zu `max` Nachkommastellen (Topic-Baum, Preise). */
export const zahlFrei = (n: number, max = 3, min = 0) => new Intl.NumberFormat(locale(), { minimumFractionDigits: min, maximumFractionDigits: max }).format(n).replace("-", "−");
/** Euro kaufmännisch auf Cent gerundet (0,005 aufwärts, negative Beträge spiegelbildlich); de: 1.234,50 €, en: €1,234.50. */
export function euroText(betrag: number | null | undefined): string {
  if (betrag == null || !Number.isFinite(betrag)) return "–";
  const cent = Math.sign(betrag) * Math.round(Math.abs(betrag) * 100 + 1e-7);
  const v = cent / 100 || 0;
  if (locale().startsWith("de")) return new Intl.NumberFormat("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v).replace("-", "−") + " €";
  return new Intl.NumberFormat(locale(), { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(v).replace("-", "−");
}
/** Zahl aus einer Eingabe: Komma oder Punkt als Dezimalzeichen, Leerzeichen und Tausenderpunkte (de) beziehungsweise -kommas (en) entfallen. */
export function zahlLesen(t: string): number | null {
  let x = t.trim().replace(/\s/g, "");
  if (!x) return null;
  if (x.includes(",") && x.includes(".")) x = locale().startsWith("de") ? x.replace(/\./g, "").replace(",", ".") : x.replace(/,/g, "");
  else x = x.replace(",", ".");
  const n = Number(x);
  return Number.isFinite(n) ? n : null;
}
/** Zahl für ein Eingabefeld in der Schreibweise der Sprache (ohne Tausendertrennung). */
export const zahlEingabe = (v: number | null) => (v == null ? "" : locale().startsWith("de") ? String(v).replace(".", ",") : String(v));
