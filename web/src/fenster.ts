/** Zeitfenster der Diagramme. Bewusst ohne Importe (Node-Test dev/fenster-test.mjs lädt die Datei direkt).
 *  Alle Kalendergrenzen (Tag, Woche ab Montag, Monat, Jahr) gelten in der Zeitzone der Installation; Tage mit 23 oder 25 Stunden stimmen. */
let TZ = "Europe/Berlin";   // Zeitzone der Installation (Standard; setzeFensterZeitzone aus zeit.ts setzt den Wert aus /api/info)
const STUNDE = 3600e3, TAG = 86400e3;
/** Kürzeste sichtbare Zeitspanne, damit eine ganz junge Reihe (ein Wert) keine Achse der Breite null ergibt. */
export const MIN_SPANNE = 10 * 60e3;
/** Auflösung: bis 2 Tage Rohwerte (vom Server verdichtet), bis 62 Tage Stundenkennzahlen, darüber Tageskennzahlen. */
export const ROH_BIS = 2 * TAG, STUNDE_BIS = 62 * TAG;
export type Ebene = "roh" | "stunde" | "tag";
export const ebeneFuer = (spanne: number): Ebene => (spanne <= ROH_BIS ? "roh" : spanne <= STUNDE_BIS ? "stunde" : "tag");
/** Rohwerte bleiben 90 Tage (app/schema.sql, add_retention_policy); ein älterer Vergleich in Rohwert-Auflösung käme leer zurück.
 *  Dann nimmt der Vergleich die nächste Verdichtung (Stundenkennzahlen), die unbegrenzt bleibt. Ein Tag Spielraum für die Löschung. */
export const ROH_TAGE = 90;
export const vergleichEbene = (ebene: Ebene, gVon: number, jetzt: number): Ebene => (ebene === "roh" && gVon < jetzt - (ROH_TAGE - 1) * TAG ? "stunde" : ebene);

const formatFuer = (tz: string) => new Intl.DateTimeFormat("sv-SE", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
let teile = formatFuer(TZ);
/** Zeitzone der Installation für die Kalendergrenzen; ungültige Namen lassen den bisherigen Wert stehen. */
export function setzeFensterZeitzone(tz: string): void {
  try { teile = formatFuer(tz); TZ = tz; } catch { /* ungültig: bisherige Zeitzone bleibt */ }
}
interface Lokal { j: number; m: number; t: number; h: number; mi: number; s: number }
/** Uhrzeit und Datum in der Zeitzone der Installation (Monat 0 bis 11). */
function lokal(t: number): Lokal {
  const p = Object.fromEntries(teile.formatToParts(t).map((x) => [x.type, x.value]));
  return { j: +p.year, m: +p.month - 1, t: +p.day, h: +p.hour % 24, mi: +p.minute, s: +p.second };
}
/** Versatz der Zeitzone zu UTC in ms am Zeitpunkt t (Sommerzeit: +2 h, Winterzeit: +1 h). */
function versatz(t: number): number {
  const p = lokal(t);
  return Date.UTC(p.j, p.m, p.t, p.h, p.mi, p.s) - Math.floor(t / 1000) * 1000;
}
/** Zeitpunkt zu einer Wanduhrzeit in der Zeitzone der Installation; Überläufe (Tag 32, Monat 12) rechnet Date.UTC um. */
export function ausLokal(j: number, m: number, t: number, h = 0, mi = 0, s = 0): number {
  const w = Date.UTC(j, m, t, h, mi, s);
  return w - versatz(w - versatz(w));
}
/** Beginn des Kalendertags (0:00 in der Zeitzone der Installation), in dem t liegt. */
export function tagesanfang(t: number): number { const p = lokal(t); return ausLokal(p.j, p.m, p.t); }

export type Einheit = "tag" | "woche" | "monat" | "jahr";
/** Beginn der Kalenderperiode, in der t liegt (Woche ab Montag 0:00, ISO 8601). */
export function periodenAnfang(t: number, e: Einheit): number {
  const p = lokal(t);
  if (e === "jahr") return ausLokal(p.j, 0, 1);
  if (e === "monat") return ausLokal(p.j, p.m, 1);
  if (e === "woche") return ausLokal(p.j, p.m, p.t - ((new Date(Date.UTC(p.j, p.m, p.t)).getUTCDay() + 6) % 7));
  return ausLokal(p.j, p.m, p.t);
}
/** Dieselbe Wanduhrzeit n Einheiten später (n < 0: früher). klemmen: 31. minus ein Monat wird der letzte Tag des Vormonats statt eines Überlaufs. */
export function verschiebe(t: number, e: Einheit, n: number, klemmen = false): number {
  const p = lokal(t);
  let { j, m, t: d } = p;
  if (e === "tag") d += n; else if (e === "woche") d += 7 * n; else if (e === "monat") m += n; else j += n;
  if (klemmen && (e === "monat" || e === "jahr")) d = Math.min(d, new Date(Date.UTC(j, m + 1, 0)).getUTCDate());
  return ausLokal(j, m, d, p.h, p.mi, p.s) + (t % 1000 + 1000) % 1000;
}
/** Datum als JJJJ-MM-TT (für Adresse und Datumswähler) in der Zeitzone der Installation. */
export function datumText(t: number): string { const p = lokal(t); return `${p.j}-${String(p.m + 1).padStart(2, "0")}-${String(p.t).padStart(2, "0")}`; }
/** JJJJ-MM-TT als Tagesanfang; ungültige Angaben ergeben NaN. */
export function ausDatum(s: string | undefined | null): number {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s ?? "");
  if (!m) return NaN;
  const [j, mo, d] = [+m[1], +m[2] - 1, +m[3]];
  const pruef = new Date(Date.UTC(j, mo, d));
  return pruef.getUTCMonth() === mo && pruef.getUTCDate() === d ? ausLokal(j, mo, d) : NaN;
}

// ---------- Zeiträume ----------
export type Vergleich = "vortag" | "vorwoche" | "vormonat" | "vorjahr";
export const VERGLEICHE: Vergleich[] = ["vortag", "vorwoche", "vormonat", "vorjahr"];
export const VERGLEICH_EINHEIT: Record<Vergleich, Einheit> = { vortag: "tag", vorwoche: "woche", vormonat: "monat", vorjahr: "jahr" };
/** Kalenderzeiträume (mit Pfeilen vor/zurück) */
export const KALENDER: Record<string, Einheit> = { tag: "tag", woche: "woche", monat: "monat", jahr: "jahr" };
/** Gleitende Zeiträume bis jetzt: feste Dauer (Stunden) oder Kalendertage gleicher Uhrzeit (Tage, Sommerzeit-fest) */
export const GLEITEND: Record<string, { ms: number } | { tage: number }> = { "1h": { ms: STUNDE }, "6h": { ms: 6 * STUNDE }, "24h": { ms: TAG }, "7d": { tage: 7 }, "30d": { tage: 30 }, "365d": { tage: 365 } };
export const istZeitraum = (id: string) => id in KALENDER || id in GLEITEND || id === "frei";

/** Gewählter Zeitraum: id, bei Kalenderzeiträumen optional ein Datum in der gezeigten Periode (leer = laufende),
 *  bei „frei“ von und bis (JJJJ-MM-TT, bis einschließlich). */
export interface Wahl { zeitraum: string; von?: string; bis?: string }

export interface Fenster {
  /** Fensteranfang (Zeitachse links, sofern Werte so alt sind) */
  von: number;
  /** Ende der geladenen Werte: jetzt, bei vergangenen Perioden deren Ende */
  bis: number;
  /** Zeitachse rechts: bis; mit Vergleich in einer laufenden Periode deren Ende, damit der ganze Vergleichszeitraum zu sehen ist */
  achsenBis: number;
  /** Vergleichsfenster (Werte, die auf die Achse gelegt werden), Versatz am Fensteranfang */
  gVon: number; gBis: number; versatz: number;
  /** Vergleichswert t auf die Achse legen: gleiche Kalenderlage (Wanduhrzeit, Tag im Monat, Datum im Jahr).
   *  NaN, wenn der Tag im gezeigten Zeitraum nicht vorkommt (31. Januar gegen Februar, 29. Februar gegen ein Nicht-Schaltjahr). */
  abbilden: (t: number) => number;
  /** Kalenderzeitraum (Tag, Woche, Monat, Jahr) */
  tag: boolean; kalender: Einheit | null;
  /** Periode enthält jetzt (Live-Aufbau ab erstem Wert); bei vergangenen Perioden false */
  laufend: boolean;
  /** Wirksamer Vergleich: der gewählte, mindestens aber der zum Zeitbereich passende (siehe passenderVergleich) */
  vergleich: Vergleich;
  /** Der gewählte Vergleich passte nicht zum Zeitbereich und wurde angehoben (Monat gegen Vortag: Vormonat) */
  angehoben: boolean;
  /** Der gewählte Vergleich (null = keiner) */
  vergleichGewaehlt: Vergleich | null;
  /** Auflösung für die Zeitachse */
  ebene: Ebene;
}

/** Tage im Monat m (0 bis 11, Überlauf erlaubt) des Jahres j. */
const tageImMonat = (j: number, m: number) => new Date(Date.UTC(j, m + 1, 0)).getUTCDate();
const abbilder = (e: Einheit) => {
  // Je Stunde einmal rechnen (Umstellungen liegen auf vollen Stunden): bei tausenden Punkten sonst spürbar langsam.
  const cache = new Map<number, number>();
  return (t: number) => {
    const h = Math.floor(t / STUNDE) * STUNDE;
    let d = cache.get(h);
    if (d === undefined) {
      // Monat und Jahr: einen Tag, den es im Zielmonat nicht gibt (31. gegen 30 Tage, 29.02. gegen 28 Tage), nicht auf den Folgemonat schieben
      const p = lokal(h);
      const fehlt = (e === "monat" && p.t > tageImMonat(p.j, p.m + 1)) || (e === "jahr" && p.t > tageImMonat(p.j + 1, p.m));
      d = fehlt ? NaN : verschiebe(h, e, 1) - h; cache.set(h, d);
    }
    return t + d;
  };
};

// ---------- Passender Vergleich zum Zeitbereich ----------
/** Rang der Vergleiche (Länge des Rücksprungs) */
const RANG: Record<Vergleich, number> = { vortag: 0, vorwoche: 1, vormonat: 2, vorjahr: 3 };
/** Kürzester sinnvoller Vergleich je Zeitbereich: der Rücksprung muss mindestens so lang sein wie der gezeigte Zeitraum, sonst überlappen
 *  Zeitraum und Vergleich (Monat gegen Vortag wären 30 von 31 Tagen dieselben). Gleiche Regel wie bei den Kosten-Kennzahlen
 *  (app/kosten.py, vergleich_fuer). Frei: nach der Zahl der Tage (1 Tag, bis 7, bis 31, darüber). */
export function mindestVergleich(w: Wahl): Vergleich {
  const z = w.zeitraum;
  if (z === "frei") {
    const a = ausDatum(w.von), b = ausDatum(w.bis);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return "vortag";   // ungültig: Rückfall 24 Std wie fensterFuer
    const tage = Math.round(Math.abs(b - a) / TAG) + 1;
    return tage <= 1 ? "vortag" : tage <= 7 ? "vorwoche" : tage <= 31 ? "vormonat" : "vorjahr";
  }
  if (z === "woche" || z === "7d") return "vorwoche";
  if (z === "monat" || z === "30d") return "vormonat";
  if (z === "jahr" || z === "365d") return "vorjahr";
  return "vortag";   // 1, 6, 24 Std, Tag
}
/** Vergleiche, die zum Zeitbereich passen (Auswahl im Diagrammmenü). */
export const passendeVergleiche = (w: Wahl): Vergleich[] => VERGLEICHE.filter((v) => RANG[v] >= RANG[mindestVergleich(w)]);
/** Wirksamer Vergleich: der gewählte, mindestens der passende. */
export const passenderVergleich = (w: Wahl, v: Vergleich): Vergleich => (RANG[v] >= RANG[mindestVergleich(w)] ? v : mindestVergleich(w));

/** Fenster für die Wahl zum Zeitpunkt jetzt. vergleich: Vergleich, falls das Diagramm einen zeigt (sonst nur zum Vorausrechnen);
 *  ein zum Zeitbereich unpassender Vergleich wird auf den passenden angehoben (passenderVergleich). */
export function fensterFuer(w: Wahl, jetzt: number, vergleich: Vergleich | null = null): Fenster {
  const art: Vergleich = vergleich ? passenderVergleich(w, vergleich) : "vortag", ve = VERGLEICH_EINHEIT[art];
  let von: number, ende: number;   // ende: rechter Rand der Periode (bei gleitenden Zeiträumen jetzt)
  const kal = KALENDER[w.zeitraum] ?? null;
  if (kal) {
    const anker = ausDatum(w.von);
    von = periodenAnfang(Number.isFinite(anker) && anker <= jetzt ? anker : jetzt, kal);
    ende = verschiebe(von, kal, 1);
  } else if (w.zeitraum === "frei" && Number.isFinite(ausDatum(w.von)) && Number.isFinite(ausDatum(w.bis))) {
    let a = ausDatum(w.von), b = ausDatum(w.bis);
    if (a > b) [a, b] = [b, a];
    von = Math.min(a, tagesanfang(jetzt)); ende = verschiebe(b, "tag", 1);
  } else {
    const g = GLEITEND[w.zeitraum] ?? GLEITEND["24h"];
    von = "ms" in g ? jetzt - g.ms : verschiebe(jetzt, "tag", -g.tage);
    ende = jetzt;
  }
  const laufend = ende > jetzt, bis = Math.min(ende, jetzt);
  const achsenBis = laufend && vergleich ? ende : bis;
  const gVon = verschiebe(von, ve, -1, true), gBis = verschiebe(kal || w.zeitraum === "frei" ? ende : bis, ve, -1);
  return { von, bis, achsenBis, gVon, gBis, versatz: von - gVon, abbilden: abbilder(ve), tag: !!kal, kalender: kal, laufend, vergleich: art, angehoben: !!vergleich && art !== vergleich, vergleichGewaehlt: vergleich, ebene: ebeneFuer(achsenBis - von) };
}
/** Pfeil zurück (-1) oder vor (+1) bei Kalenderzeiträumen: Datum der neuen Periode, "" für die laufende, null wenn es nicht weitergeht (Zukunft). */
export function blaettern(w: Wahl, jetzt: number, richtung: -1 | 1): string | null {
  const kal = KALENDER[w.zeitraum]; if (!kal) return null;
  const f = fensterFuer(w, jetzt), neu = verschiebe(f.von, kal, richtung);
  if (neu > jetzt) return null;
  return verschiebe(neu, kal, 1) > jetzt ? "" : datumText(neu);
}
/** Linker Rand der Zeitachse: der spätere von Fensteranfang und erstem vorhandenen Wert; mindestens MIN_SPANNE vor dem rechten Rand. */
export function linkerRand(von: number, bis: number, ersterWert: number): number {
  const l = Number.isFinite(ersterWert) ? Math.max(von, ersterWert) : von;
  return Math.min(l, bis - MIN_SPANNE);
}
/** Ende eines Kennzahl-Abschnitts, der bei t beginnt (Stunde oder Kalendertag). */
export const abschnittEnde = (t: number, e: Ebene) => (e === "tag" ? verschiebe(t, "tag", 1) : e === "stunde" ? t + STUNDE : t);

// ---------- Balken: Raster je Abschnitt (Stunde, Kalendertag, Woche ab Montag, Monat, Jahr) ----------
export type Raster = "stunde" | "tag" | "woche" | "monat" | "jahr";
export const RASTER: Raster[] = ["stunde", "tag", "woche", "monat", "jahr"];
/** Raster passend zur Spanne des Zeitraums: bis 2 Tage Stunden, bis 62 Tage Tage, bis 400 Tage Monate, darüber Jahre. */
export const rasterFuer = (spanne: number): Raster => (spanne <= ROH_BIS ? "stunde" : spanne <= STUNDE_BIS ? "tag" : spanne <= 400 * TAG ? "monat" : "jahr");
/** Ende des Abschnitts, der bei t beginnt (Kalendergrenzen in der Zeitzone der Installation). */
export const rasterEnde = (t: number, r: Raster): number => (r === "stunde" ? t + STUNDE : verschiebe(t, r, 1));
/** Mitte des Abschnitts: dort steht der Balken auf der Zeitachse. */
export const rasterMitte = (t: number, r: Raster): number => t + (rasterEnde(t, r) - t) / 2;
/** Beginn des Abschnitts, in dem t liegt. */
export const rasterAnfang = (t: number, r: Raster): number => (r === "stunde" ? Math.floor(t / STUNDE) * STUNDE : periodenAnfang(t, r));
