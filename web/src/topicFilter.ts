import type { Auswahl, Reihe, TopicEintrag } from "./types";
import { mqttPasst } from "./muster";

/** Filter der Seite Topics. Er gilt für die ganze Sitzung (Browser-Tab) und überlebt den Seitenwechsel. */
export interface TopicFilter {
  text: string;                       // mehrere Wörter: alle müssen im Topic-Pfad vorkommen
  nurWerte: boolean;                  // reinen Text ausblenden
  aufz: "alle" | "ja" | "nein";       // nur aufgezeichnete / nur nicht aufgezeichnete
  aktivMs: number;                    // 0 = egal, sonst: Nachricht in den letzten x Millisekunden
  quelle: string;                     // erste Ebene des Baums, leer = alle
}
export const LEERER_FILTER: TopicFilter = { text: "", nurWerte: false, aufz: "alle", aktivMs: 0, quelle: "" };
export const AKTIV_STUFEN = [{ ms: 5 * 60e3, label: "5 min" }, { ms: 3600e3, label: "1 h" }, { ms: 24 * 3600e3, label: "24 h" }] as const;
export const filterAktiv = (f: TopicFilter) => f.text.trim() !== "" || f.nurWerte || f.aufz !== "alle" || f.aktivMs > 0 || f.quelle !== "";

const SCHLUESSEL = "mqttstat.topicfilter.v1";
export const ladeFilter = (): TopicFilter => {
  try {
    const x = JSON.parse(sessionStorage.getItem(SCHLUESSEL) ?? "{}") as Partial<TopicFilter>;
    return {
      text: typeof x.text === "string" ? x.text : "", nurWerte: x.nurWerte === true,
      aufz: x.aufz === "ja" || x.aufz === "nein" ? x.aufz : "alle",
      aktivMs: AKTIV_STUFEN.some((a) => a.ms === x.aktivMs) ? (x.aktivMs as number) : 0,
      quelle: typeof x.quelle === "string" ? x.quelle : "",
    };
  } catch { return LEERER_FILTER; }
};
export const speichereFilter = (f: TopicFilter) => { try { sessionStorage.setItem(SCHLUESSEL, JSON.stringify(f)); } catch { /* ok */ } };

/** Zeichnet etwas dieses Topic oder eines seiner Felder auf (Einzelwahl oder Muster)? */
export function aufgezeichnetSet(reihen: Reihe[], auswahl: Auswahl[], topics: TopicEintrag[]): Set<string> {
  const aktiv = new Set(reihen.filter((r) => !r.beendet).map((r) => r.broker + "\u0000" + r.topic));
  const muster = auswahl.filter((a) => a.aktiv && /[+#]/.test(a.muster));
  const aus = new Set<string>();
  for (const t of topics) if (aktiv.has(t.broker + "\u0000" + t.topic) || muster.some((a) => a.broker === t.broker && mqttPasst(a.muster, t.topic))) aus.add(t.broker + "\u0000" + t.topic);
  return aus;
}

export function topicPasst(t: TopicEintrag, f: TopicFilter, aufgezeichnet: boolean, jetzt: number): boolean {
  const pfad = [t.pfad ?? t.topic, t.name ?? ""].join(" ").toLowerCase();   // Home Assistant: auch Bereich und Anzeigename
  for (const w of f.text.toLowerCase().split(/\s+/)) if (w && !pfad.includes(w)) return false;
  if (f.quelle && (t.pfad ?? t.topic).split("/")[0] !== f.quelle) return false;
  if (f.nurWerte && t.typ === "text") return false;
  if (f.aufz === "ja" && !aufgezeichnet) return false;
  if (f.aufz === "nein" && aufgezeichnet) return false;
  if (f.aktivMs > 0 && jetzt - t.zeit > f.aktivMs) return false;
  return true;
}
