// Schmale Schicht über fetch: JSON in, JSON aus, Fehlertext der API als Meldung.
import type { Art, Auswahl, Beispiel, Broker, BrokerStatus, Eingang, Dashboard, Ereignis, Kachel, Reihe, TopicEintrag, Typ, Uebersicht, Aufbewahrung } from "./types";
import { ebeneFuer, type Ebene, type Raster } from "./fenster";
import { euroText } from "./zeit";
import { sprache, T } from "./texte";
import { csvFormat } from "./csv";

/** Pfad, unter dem die Oberfläche liegt: leer bei / , unter Home-Assistant-Ingress /api/hassio_ingress/<token>.
 * Alle Aufrufe an /api gehen relativ dazu (sonst landeten sie bei der API von Home Assistant). */
export const BASIS = (() => { try { return new URL(".", location.href).pathname.replace(/\/$/, ""); } catch { return ""; } })();
export const apiUrl = (pfad: string) => (pfad.startsWith("/") ? BASIS + pfad : pfad);

export class ApiFehler extends Error { constructor(public status: number, text: string) { super(text); } }

async function anfrage<T>(methode: string, pfad: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    // Accept-Language: Fehlertexte der API in der Sprache der Oberfläche
    const kopf: Record<string, string> = { "accept-language": sprache() };
    if (body !== undefined) kopf["content-type"] = "application/json";
    r = await fetch(apiUrl(pfad), { method: methode, headers: kopf, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch { throw new ApiFehler(0, T.serverWeg); }
  if (r.status === 401 && pfad.startsWith("/api/")) window.dispatchEvent(new Event("anmeldung-noetig"));   // Sitzung abgelaufen: Anmeldemaske
  if (!r.ok) {
    let text = T.a.fehlerCode(r.status);
    try { const j = await r.json(); const d = j.detail; text = typeof d === "string" ? d : Array.isArray(d) ? d.map((x: { msg?: string }) => x.msg).filter(Boolean).join("; ") : text; } catch { /* kein JSON */ }
    throw new ApiFehler(r.status, text);
  }
  return r.status === 204 ? (undefined as T) : ((await r.json()) as T);
}
export const holen = <T>(pfad: string) => anfrage<T>("GET", pfad);
export const senden = <T>(methode: "POST" | "PATCH" | "PUT" | "DELETE", pfad: string, body?: unknown) => anfrage<T>(methode, pfad, body);

const ms = (iso: string | null | undefined) => (iso ? Date.parse(iso) : null);

interface BrokerApi {
  id: number; name: string; host: string; port: number; benutzer: string; passwort_gesetzt: boolean; aktiv: boolean; status: string; hinweis: string; status_seit: string | null; letzte_nachricht: string | null; topics: number;
  typ?: string; url?: string; token_gesetzt?: boolean; supervisor?: boolean; zustaende?: Record<string, number>; zustaende_eigen?: boolean;
  erlaubte_ips?: string[]; direkt?: boolean; rate_pro_minute?: number; schluessel_gesetzt?: boolean; schluessel_erneuert?: string | null; beispiel?: Beispiel;
}
export const statusAusApi = (s: string): BrokerStatus => (s === "verbunden" || s === "inaktiv" || s === "bereit" ? s : "getrennt");
export const brokerAusApi = (b: BrokerApi): Broker => ({
  id: String(b.id), name: b.name, host: b.host, port: b.port, benutzer: b.benutzer, passwortGesetzt: b.passwort_gesetzt, aktiv: b.aktiv,
  status: statusAusApi(b.status), hinweis: b.hinweis, seit: ms(b.status_seit), letzteNachricht: ms(b.letzte_nachricht), topics: b.topics,
  typ: b.typ === "http" ? "http" : b.typ === "ha" ? "ha" : "mqtt",
  ha: b.typ === "ha" ? { url: b.url ?? b.host, tokenGesetzt: !!b.token_gesetzt, supervisor: !!b.supervisor, zustaende: b.zustaende ?? {}, zustaendeEigen: !!b.zustaende_eigen } : undefined,
  http: b.typ === "http" ? { erlaubteIps: b.erlaubte_ips ?? [], direkt: !!b.direkt, ratePro: b.rate_pro_minute ?? 600, schluesselGesetzt: !!b.schluessel_gesetzt, schluesselErneuert: ms(b.schluessel_erneuert), adresse: b.beispiel?.adresse ?? "" } : undefined,
});
export const ladeBroker = async () => (await holen<BrokerApi[]>("/api/broker")).map(brokerAusApi);

interface ReiheApi { id: number; broker_id: number; topic: string; feld: string; typ: string; art: Art; name: string; einheit: string; beschreibung: string; raum: string; tags: string[]; auswahl_id: number | null; auswahl_muster: string | null; auswahl_mehrere: boolean; beendet: boolean; pausiert: boolean; meta_auto?: string[]; angelegt_von?: string; zweck?: string; meta_agent?: string[]; farbe?: string | null;
  richtung?: string; preis_art?: string; preis_fest?: number | null; preis_reihe?: number | null; preis_einheit?: string; meta_manuell?: string[] }
export const reiheAusApi = (r: ReiheApi): Reihe => ({
  id: String(r.id), topic: r.topic, feld: r.feld || undefined, broker: String(r.broker_id), name: r.name, einheit: r.einheit, beschreibung: r.beschreibung,
  raum: r.raum, tags: r.tags, art: r.art, typ: r.typ === "zustand" ? "zustand" : "zahl", pausiert: r.pausiert, beendet: r.beendet,
  auswahlId: r.auswahl_id == null ? null : String(r.auswahl_id), muster: r.auswahl_muster, auswahlMehrere: r.auswahl_mehrere, metaAuto: r.meta_auto ?? [],
  angelegtVon: r.angelegt_von ?? "nutzer", zweck: r.zweck ?? "", metaAgent: r.meta_agent ?? [], farbe: r.farbe ?? null,
  richtung: r.richtung === "erzeugung" ? "erzeugung" : "bezug", preisArt: r.preis_art === "fest" || r.preis_art === "reihe" ? r.preis_art : "ohne",
  preisFest: r.preis_fest ?? null, preisReihe: r.preis_reihe == null ? null : String(r.preis_reihe), preisEinheit: r.preis_einheit === "eur" ? "eur" : "ct",
  metaManuell: r.meta_manuell ?? [],
});
export const ladeReihen = async () => (await holen<ReiheApi[]>("/api/reihen")).map(reiheAusApi);

interface AuswahlApi { id: number; broker_id: number; muster: string; feld: string; aktiv: boolean; angelegt_von?: string; zweck?: string }
export const ladeAuswahl = async (): Promise<Auswahl[]> =>
  (await holen<AuswahlApi[]>("/api/auswahl")).map((a) => ({ id: String(a.id), broker: String(a.broker_id), muster: a.muster, feld: a.feld, aktiv: a.aktiv, angelegtVon: a.angelegt_von ?? "nutzer", zweck: a.zweck ?? "" }));

interface HaInfo { entity_id?: string; name?: string; bereich?: string; einheit?: string }
interface BaumApi { topics: { topic: string; wert: string; zeit: string; typ: string; felder: Record<string, string> | null; anzahl: number; info?: HaInfo }[] }
export const ladeBaum = async (broker: string): Promise<TopicEintrag[]> =>
  (await holen<BaumApi>(`/api/broker/${broker}/baum`)).topics.map((t) => ({
    topic: t.topic, typ: (["zahl", "zustand", "json", "text"].includes(t.typ) ? t.typ : "text") as Typ, broker, letzter: t.wert, zeit: Date.parse(t.zeit), anzahl: t.anzahl,
    felder: t.felder ? Object.entries(t.felder).map(([name, wert]) => ({ name, wert })) : undefined,
    // Home Assistant: Anzeigename und Bereich; der Baum gruppiert nach Bereich, dann Domain (Topic bleibt domain/objekt)
    ...(t.info?.entity_id ? { name: t.info.name, bereich: t.info.bereich, pfad: `${t.info.bereich || T.ha.ohneBereich}/${t.topic}` } : {}),
  }));

/** HTTP-Eingang: letzte Eingänge einer Quelle (seit dem letzten Start der App). */
export const ladeEingaenge = async (quelle: string): Promise<Eingang[]> =>
  (await holen<{ zeit: string; name: string; wert: string; ergebnis: string }[]>(`/api/eingang/quellen/${quelle}/protokoll`)).map((e) => ({ ...e, zeit: Date.parse(e.zeit) }));

interface DashboardApi { id: number; name: string; layout: { kacheln?: Kachel[]; kennzahlen?: (string | number)[] }; angelegt_von?: string; zweck?: string }
export const dashboardAusApi = (d: DashboardApi): Dashboard => ({ id: String(d.id), name: d.name, kacheln: d.layout.kacheln ?? [], ...(Array.isArray(d.layout.kennzahlen) ? { kennzahlen: d.layout.kennzahlen.map(String) } : {}), angelegtVon: d.angelegt_von ?? "nutzer", zweck: d.zweck ?? "" });
/** Agenten-Kennzeichnung: "agent/<name>" -> "<name>", sonst null (vom Nutzer). */
export const agentName = (von: string | undefined) => (von && von.startsWith("agent/") ? von.slice(6) : null);
export const ladeDashboards = async () => (await holen<DashboardApi[]>("/api/dashboards")).map(dashboardAusApi);
/** Layout, das der Server speichert: Diagramme und (falls gewählt) die Kennzahlen. */
export const layoutVon = (d: Dashboard) => ({ kacheln: d.kacheln, ...(d.kennzahlen ? { kennzahlen: d.kennzahlen } : {}) });
export const speichereDashboard = (d: Dashboard) => senden("PUT", `/api/dashboards/${d.id}`, { name: d.name, layout: layoutVon(d) });

interface EreignisApi { zeit: string; broker_id: number | null; art: string; text: string }
export const ladeEreignisse = async (): Promise<Ereignis[]> =>
  (await holen<EreignisApi[]>("/api/ereignisse?limit=100")).map((e, i) => ({
    id: `${e.zeit}-${i}`, zeit: Date.parse(e.zeit), stufe: e.art.includes("fehler") ? "fehler" : e.art === "getrennt" ? "warnung" : "info",
    art: e.art, roh: e.text,
  }));

interface UebersichtApi { reihe_id: number; letzter_zeit: string | null; letzter_wert: number | null; stunde: { minimum: number | null; maximum: number | null; mittel: number | null; anzahl: number; verbrauch: number | null }; verlauf: number[] }
export const ladeUebersicht = async (): Promise<Uebersicht[]> =>
  (await holen<UebersichtApi[]>("/api/uebersicht")).map((u) => ({
    reiheId: String(u.reihe_id), letzterWert: u.letzter_wert, letzterZeit: ms(u.letzter_zeit), verlauf: u.verlauf,
    minimum: u.stunde.minimum, maximum: u.stunde.maximum, mittel: u.stunde.mittel, anzahl: u.stunde.anzahl, verbrauch: u.stunde.verbrauch,
  }));

export const ladeAufbewahrung = async (): Promise<Aufbewahrung> => {
  const a = await holen<{ roh_tage: number | null; datenbank_bytes: number; roh_bytes: number; kennzahl_bytes: number; frei_bytes: number }>("/api/aufbewahrung");
  return { rohTage: a.roh_tage, datenbankBytes: a.datenbank_bytes, rohBytes: a.roh_bytes, kennzahlBytes: a.kennzahl_bytes, freiBytes: a.frei_bytes };
};

export type Punkte = [number, number][];
/** Band einer Kennzahl-Reihe: [Abschnittsbeginn, Minimum, Maximum] */
export type Band = [number, number, number][];
/** Rohwerte: höchstens so viele Punkte über den ganzen Zeitraum, vom Server in Zeitfenster zusammengefasst (sonst füllt ein Sekundentakt das Limit mit den ältesten Werten). */
const PUNKTE = 2000;
const iso = (ms: number) => encodeURIComponent(new Date(ms).toISOString());
/** Rohwerte einer Reihe als [Zeit in ms, Wert] (Zustände: letzter Wert je Zeitfenster). */
export async function ladeWerte(reihe: string, von: number, bis: number): Promise<Punkte> {
  const rows = await holen<{ zeit: string; wert: number }[]>(`/api/reihen/${reihe}/werte?von=${iso(von)}&bis=${iso(bis)}&ebene=roh&limit=50000&punkte=${PUNKTE}`);
  return rows.map((r) => [Date.parse(r.zeit), r.wert]);
}
/** Stunden- oder Tageskennzahlen mehrerer Reihen in einer Abfrage: Mittel (zeitgewichtet; bei Zuständen Anteil „ein“) und Band Minimum bis Maximum. */
export async function ladeKennzahlWerte(reihen: string[], von: number, bis: number, ebene: "stunde" | "tag"): Promise<Record<string, { punkte: Punkte; band: Band }>> {
  if (!reihen.length) return {};
  const roh = await holen<Record<string, [string, number | null, number | null, number | null][]>>(`/api/werte?reihen=${reihen.join(",")}&von=${iso(von)}&bis=${iso(bis)}&ebene=${ebene}`);
  return Object.fromEntries(Object.entries(roh).map(([id, rows]) => {
    const punkte: Punkte = [], band: Band = [];
    for (const [z, mittel, min, max] of rows) {
      const t = Date.parse(z);
      if (mittel != null) punkte.push([t, mittel]);
      if (min != null && max != null) band.push([t, min, max]);
    }
    return [id, { punkte, band }];
  }));
}
/** CSV in derselben Auflösung wie das Diagramm (Tageskennzahlen ab 62 Tagen, Stundenkennzahlen ab 2 Tagen); Trenn- und Dezimalzeichen
 *  nach der Wahl in Settings › Darstellung (Standard nach Sprache), Spaltenköpfe in der Sprache der Oberfläche. */
export const csvAdresse = (reihen: string[], von: number, bis: number, name: string, ebene: Ebene = ebeneFuer(bis - von)) =>
  BASIS + `/api/export.csv?reihen=${reihen.join(",")}&von=${iso(von)}&bis=${iso(bis)}&ebene=${ebene}&name=${encodeURIComponent(name)}&trenner=${csvFormat().trenner}&dezimal=${csvFormat().dezimal}&sprache=${sprache()}`;

/** Balken je Rasterabschnitt: [Beginn in ms, Verbrauch, Betrag in Euro (Kosten oder Ertrag; null ohne Preis), Mittel (Momentwerte), Verbrauch ohne Preis] */
export type BalkenZeile = [number, number | null, number | null, number | null, number];
export interface VerbrauchReihe { richtung: "bezug" | "erzeugung"; preisArt: string; zeilen: BalkenZeile[]; summe: { verbrauch: number | null; kosten?: number | null; ertrag?: number | null } }
/** Verbrauch, Kosten (bzw. Ertrag) und Mittel je Raster für mehrere Reihen; gerechnet in der Datenbank (app/kosten.py). */
export async function ladeVerbrauch(reihen: string[], von: number, bis: number, raster: Raster): Promise<Record<string, VerbrauchReihe>> {
  if (!reihen.length) return {};
  const d = await holen<{ reihen: Record<string, { richtung: string; preis_art: string; zeilen: [string, number | null, number | null, number | null, number][]; summe: VerbrauchReihe["summe"] }> }>(`/api/verbrauch?reihen=${reihen.join(",")}&von=${iso(von)}&bis=${iso(bis)}&raster=${raster}`);
  return Object.fromEntries(Object.entries(d.reihen).map(([id, r]) => [id, {
    richtung: r.richtung === "erzeugung" ? "erzeugung" : "bezug", preisArt: r.preis_art, summe: r.summe,
    zeilen: r.zeilen.map(([z, v, b, m, o]) => [Date.parse(z), v, b, m, o ?? 0] as BalkenZeile),
  }]));
}
export interface KostenTeil { kosten: number; ertrag: number; netto: number; stunden_ohne_preis: number; von: string; bis: string }
export interface KostenPeriode extends KostenTeil { periode: "heute" | "woche" | "monat" | "jahr"; vergleich: KostenTeil & { rueck: string }; differenz_netto: number }
export const ladeKostenKennzahlen = (vergleich: string) => holen<{ reihen: number[]; perioden: KostenPeriode[] }>(`/api/kosten/kennzahlen?vergleich=${vergleich}`);
/** Euro für die Anzeige (Formatierung nach Sprache in zeit.ts). */
export const euro = euroText;
