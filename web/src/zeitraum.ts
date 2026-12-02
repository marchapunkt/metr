import type { Zeitraum } from "./types";
import { T } from "./texte";

/** Reihenfolge nach Länge: jeder gleitende Zeitraum steht neben seinem Kalender-Gegenstück („Tag“ direkt nach „24 Std“). */
// tag: Kalendertag ab 0:00 in der Zeitzone der Installation; woche: Kalenderwoche ab Montag; frei: von–bis per Datumswähler.
// Die Beschriftung liest der Getter bei jedem Rendern (Sprachwechsel ohne Neuladen).
const z = (id: string): Zeitraum => ({ id, get label() { return T.zeitraum.namen[id] ?? id; } });
export const ZEITRAEUME: Zeitraum[] = ["1h", "6h", "24h", "tag", "7d", "woche", "30d", "monat", "365d", "jahr", "frei"].map(z);
export { fensterFuer, tagesanfang, istZeitraum, VERGLEICHE, type Vergleich, type Wahl } from "./fenster";
