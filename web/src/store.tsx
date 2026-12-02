import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { standardName } from "./alias";
import { T } from "./texte";
import type { Auswahl, Broker, Dashboard, Kachel, Reihe, TopicEintrag } from "./types";
import { ApiFehler, apiUrl, statusAusApi, dashboardAusApi, ladeAuswahl, ladeBaum, ladeBroker, ladeDashboards, ladeReihen, senden, speichereDashboard, layoutVon } from "./api";
import { mqttPasst } from "./muster";
import { ladeFilter, speichereFilter, type TopicFilter } from "./topicFilter";
import { ansichtAbfrage, lies, type Ort } from "./router";
import { istZeitraum, KALENDER, VERGLEICHE, ausDatum, type Vergleich } from "./fenster";

interface Letzter { zeit: number; wert: number }
interface Zustand {
  brokers: Broker[]; reihen: Reihe[]; auswahl: Auswahl[]; topics: TopicEintrag[]; dashboards: Dashboard[];
  aktivDashboard: string; zeitraum: string; live: boolean; baumBroker: string; topicFilter: TopicFilter;
  /** Kalenderzeitraum: Datum in der gezeigten Periode (leer = laufende); frei: von und bis (JJJJ-MM-TT); vergleich: Vortag bis Vorjahr */
  zvon: string; zbis: string; vergleich: Vergleich;
  geladen: boolean; ladefehler: string; strom: boolean; datenbank: boolean; collector: boolean; letzte: Record<string, Letzter>;
}
const SCHLUESSEL = "mqttstat.ui.v1";
type Ansicht = Pick<Zustand, "zeitraum" | "zvon" | "zbis" | "vergleich">;
const datumOk = (d: unknown): d is string => typeof d === "string" && Number.isFinite(ausDatum(d));
/** Ansicht aus Adresse oder Speicher prüfen: unbekannte Werte fallen weg (Kalenderzeitraum ohne Datum = laufende Periode). */
function ansichtPruefen(a: { zeitraum?: unknown; von?: unknown; bis?: unknown; vergleich?: unknown }): Partial<Ansicht> {
  const out: Partial<Ansicht> = {};
  if (typeof a.zeitraum === "string" && istZeitraum(a.zeitraum)) {
    const z = a.zeitraum;
    if (z === "frei" && !(datumOk(a.von) && datumOk(a.bis))) { /* frei ohne gültige Daten: ignorieren */ }
    else { out.zeitraum = z; out.zvon = (z === "frei" || KALENDER[z]) && datumOk(a.von) ? a.von : ""; out.zbis = z === "frei" && datumOk(a.bis) ? a.bis : ""; }
  }
  if (VERGLEICHE.includes(a.vergleich as Vergleich)) out.vergleich = a.vergleich as Vergleich;
  return out;
}
const prefs = (): Partial<Pick<Zustand, "aktivDashboard" | "live" | "baumBroker"> & Ansicht> => {
  try {
    const p = JSON.parse(localStorage.getItem(SCHLUESSEL) ?? "{}");
    // Gespeichert bleiben Zeitraum, Vergleich und eine freie Wahl; eine zurückgeblätterte Kalenderperiode beginnt wieder bei der laufenden.
    return { aktivDashboard: p.aktivDashboard, live: p.live, baumBroker: p.baumBroker, ...ansichtPruefen({ zeitraum: p.zeitraum, von: p.zeitraum === "frei" ? p.zvon : "", bis: p.zbis, vergleich: p.vergleich }) };
  } catch { return {}; }
};
const ohneLeere = <T extends object>(o: T) => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined)) as Partial<T>;
/** Direktlink #/dashboard/<id>?zeitraum=…&von=…&bis=…&vergleich=…: hat Vorrang vor dem Browser-Speicher. */
const ausAdresse = (o: Ort = lies()): Partial<Pick<Zustand, "aktivDashboard"> & Ansicht> =>
  ({ ...(o.dashboard ? { aktivDashboard: o.dashboard } : {}), ...ansichtPruefen(o) });
/** Abfrage der Ansicht für die Adresse: Vergleich nur, wenn nicht Vortag (Standard). */
export const ansichtFuerAdresse = (z: Ansicht) => ansichtAbfrage({ zeitraum: z.zeitraum, von: z.zvon, bis: z.zeitraum === "frei" ? z.zbis : "", vergleich: z.vergleich === "vortag" ? "" : z.vergleich });
const start = (): Zustand => ({
  brokers: [], reihen: [], auswahl: [], topics: [], dashboards: [], aktivDashboard: "", zeitraum: "24h", zvon: "", zbis: "", vergleich: "vortag", live: true, baumBroker: "", topicFilter: ladeFilter(),
  geladen: false, ladefehler: "", strom: false, datenbank: true, collector: true, letzte: {}, ...ohneLeere(prefs()), ...ausAdresse(),
});

interface Meldung { id: number; text: string }
interface Api {
  s: Zustand; jetzt: number; meldungen: Meldung[]; melde: (t: string) => void;
  set: (f: (z: Zustand) => Zustand) => void;
  reihe: (id: string) => Reihe | undefined;
  dashboard: Dashboard | undefined;
  aendereKachel: (kid: string, f: (k: Kachel) => Kachel) => void;
  aendereDashboard: (f: (d: Dashboard) => Dashboard) => void;
  neuesDashboard: (name: string, kopie?: Dashboard) => Promise<void>;
  loescheDashboard: (id: string) => Promise<void>;
  zeichneAuf: (topic: string, feld?: string, broker?: string, art?: "momentwert" | "zaehler") => Promise<Reihe | null>;
  zeichneMusterAuf: (muster: string, broker: string) => Promise<boolean>;
  zeichneListeAuf: (liste: { topic: string; feld?: string; broker: string }[]) => Promise<number>;
  beenden: (reiheId: string) => Promise<void>;
  entferneAuswahl: (id: string) => Promise<void>;
  pausiere: (reiheId: string) => Promise<void>;
  neuLaden: () => Promise<Reihe[]>;
  setzeAlias: (reiheId: string, alias: string, bekannt?: Reihe) => Promise<boolean>;
  setzeFarbe: (reiheId: string, farbe: string | null) => Promise<boolean>;
  fehler: (e: unknown) => void;
  baumNutzen: (an: boolean) => void;
}
const Ctx = createContext<Api | null>(null);
export const useStore = () => { const c = useContext(Ctx); if (!c) throw new Error("Store fehlt"); return c; };

const ZAHLIG = /^[+-]?(\d+([.,]\d+)?|[.,]\d+)([eE][+-]?\d+)?$/;
export const aufzeichenbar = (wert: string) => ZAHLIG.test(wert.trim()) || ["on", "off", "true", "false", "ein", "aus", "an"].includes(wert.trim().toLowerCase());

let zaehler = 0;
export function StoreProvider({ children }: { children: ReactNode }) {
  const [s, setS] = useState<Zustand>(start);
  const [jetzt, setJetzt] = useState(() => Date.now());
  const [meldungen, setMeldungen] = useState<Meldung[]>([]);
  const [baumAktiv, setBaumAktiv] = useState(0);
  const sRef = useRef(s); sRef.current = s;
  const gespeichert = useRef(new Map<string, string>());   // Dashboard-Id -> zuletzt gespeicherter Stand
  const timer = useRef(new Map<string, number>());

  const melde = useCallback((text: string) => {
    const id = ++zaehler; setMeldungen((m) => [...m, { id, text }]);
    setTimeout(() => setMeldungen((m) => m.filter((x) => x.id !== id)), 4500);
  }, []);
  const fehler = useCallback((e: unknown) => melde(e instanceof ApiFehler || e instanceof Error ? e.message : T.a.unbekannterFehler), [melde]);
  useEffect(() => { speichereFilter(s.topicFilter); }, [s.topicFilter]);
  const set = useCallback((f: (z: Zustand) => Zustand) => setS((z) => f(z)), []);

  useEffect(() => {
    try { localStorage.setItem(SCHLUESSEL, JSON.stringify({ aktivDashboard: s.aktivDashboard, zeitraum: s.zeitraum, zvon: s.zvon, zbis: s.zbis, vergleich: s.vergleich, live: s.live, baumBroker: s.baumBroker })); } catch { /* voll */ }
  }, [s.aktivDashboard, s.zeitraum, s.zvon, s.zbis, s.vergleich, s.live, s.baumBroker]);

  // ---------- Laden ----------
  const neuLaden = useCallback(async () => {
    try {
      const [brokers, reihen, auswahl] = await Promise.all([ladeBroker(), ladeReihen(), ladeAuswahl()]);
      setS((z) => ({ ...z, brokers, reihen, auswahl, ladefehler: "" }));
      return reihen;
    } catch (e) { setS((z) => ({ ...z, ladefehler: e instanceof Error ? e.message : T.a.ladenFehlgeschlagen })); return sRef.current.reihen; }
  }, []);
  useEffect(() => {
    (async () => {
      try {
        let ds = await ladeDashboards();
        if (ds.length === 0) ds = [dashboardAusApi(await senden("POST", "/api/dashboards", { name: T.store.dashboardStandard, layout: { kacheln: [] } }))];
        for (const d of ds) gespeichert.current.set(d.id, JSON.stringify({ n: d.name, k: d.kacheln, z: d.kennzahlen }));
        await neuLaden();
        const link = lies().dashboard;
        if (link && !ds.some((d) => d.id === link)) melde(T.store.dashboardFehltErstes(link));
        setS((z) => ({ ...z, dashboards: ds, aktivDashboard: ds.some((d) => d.id === z.aktivDashboard) ? z.aktivDashboard : ds[0].id, geladen: true }));
      } catch (e) { setS((z) => ({ ...z, geladen: true, ladefehler: e instanceof Error ? e.message : T.a.ladenFehlgeschlagen })); }
    })();
  }, [neuLaden, melde]);

  // ---------- Adresse und aktives Dashboard abgleichen (Direktlink, nicht nur Browser-Speicher) ----------
  // Adresse geändert (Link geöffnet, Zurück im Browser): dieses Dashboard zeigen, unbekannte Id melden.
  useEffect(() => {
    const f = () => {
      const o = lies();
      const z = sRef.current;
      // Ansicht aus dem Link übernehmen (Zeitraum mit von/bis, Vergleich); ein Link ohne Ansicht lässt die bisherige stehen
      const a = ansichtPruefen(o);
      if (Object.keys(a).length && (["zeitraum", "zvon", "zbis", "vergleich"] as const).some((k) => a[k] !== undefined && a[k] !== z[k])) setS((x) => ({ ...x, ...a }));
      if (o.seite === "dashboard" && !o.dashboard && z.geladen && z.aktivDashboard) { location.replace(`#/dashboard/${z.aktivDashboard}`); return; }
      if (!o.dashboard || !z.geladen || o.dashboard === z.aktivDashboard) return;
      if (z.dashboards.some((d) => d.id === o.dashboard)) setS((x) => ({ ...x, aktivDashboard: o.dashboard }));
      else melde(T.store.dashboardFehlt(o.dashboard));
    };
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, [melde]);
  // Aktives Dashboard oder Ansicht gewechselt (Reiter, Zeitraum, Pfeile, freie Wahl, Vergleich): Adresse nachziehen, damit sie teilbar ist und Neuladen sie behält.
  const ansichtGeaendert = useRef(false);
  const erste = useRef(true);
  useEffect(() => { if (erste.current) { erste.current = false; return; } ansichtGeaendert.current = true; }, [s.zeitraum, s.zvon, s.zbis, s.vergleich]);
  useEffect(() => {
    if (!s.geladen || !s.aktivDashboard) return;
    const o = lies();
    if (o.seite !== "dashboard") return;
    // Ein Link ohne Abfrage bleibt so, bis die Ansicht geändert wird
    const abfrage = o.zeitraum || ansichtGeaendert.current ? ansichtFuerAdresse(s) : "";
    const ziel = `#/dashboard/${s.aktivDashboard}${abfrage}`;
    if (location.hash !== ziel && (o.dashboard !== s.aktivDashboard || abfrage)) location.replace(ziel);
  }, [s.geladen, s.aktivDashboard, s.zeitraum, s.zvon, s.zbis, s.vergleich]);   // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- Live-Strom (SSE) ----------
  useEffect(() => {
    // Nur ein sichtbares Fenster hält den Strom offen (Browser erlauben je Ursprung nur wenige Verbindungen).
    let es: EventSource | null = null;
    const oeffnen = () => {
      if (es) return;
      es = new EventSource(apiUrl("/api/live"));
      anschliessen(es);
    };
    const schliessen = () => { es?.close(); es = null; setS((z) => (z.strom ? { ...z, strom: false } : z)); };
    const sicht = () => (document.visibilityState === "visible" ? oeffnen() : schliessen());
    const anschliessen = (es: EventSource) => {
      es.addEventListener("tick", (ev) => {
        const d = JSON.parse((ev as MessageEvent).data) as { zeit: string; collector: string; brokers: Record<string, { status: string; seit: string | null; hinweis: string; letzte_nachricht: string | null; topics: number }>; reihen: Record<string, { zeit: string; wert: number }> };
        const letzte: Record<string, Letzter> = {};
        for (const [id, v] of Object.entries(d.reihen)) letzte[id] = { zeit: Date.parse(v.zeit), wert: v.wert };
        setS((z) => ({
          ...z, strom: true, datenbank: true, collector: d.collector === "ok", letzte,
          brokers: z.brokers.map((b) => {
            const c = d.brokers[b.id];
            if (!b.aktiv) return { ...b, status: "inaktiv" };
            if (!c) return { ...b, status: "getrennt", topics: 0 };
            return { ...b, status: statusAusApi(c.status), hinweis: c.hinweis, seit: c.seit ? Date.parse(c.seit) : null, letzteNachricht: c.letzte_nachricht ? Date.parse(c.letzte_nachricht) : null, topics: c.topics };
          }),
        }));
        if (sRef.current.live) setJetzt(Date.parse(d.zeit));
      });
      es.addEventListener("fehler", () => setS((z) => ({ ...z, datenbank: false })));
      es.onerror = () => setS((z) => (z.strom ? { ...z, strom: false } : z));
    };
    sicht();
    document.addEventListener("visibilitychange", sicht);
    return () => { document.removeEventListener("visibilitychange", sicht); es?.close(); es = null; };
  }, []);
  // Live wieder einschalten: sofort aktuell
  useEffect(() => { if (s.live) setJetzt(Date.now()); }, [s.live]);

  // ---------- Topic-Baum (nur solange eine Ansicht ihn zeigt) ----------
  const baumNutzen = useCallback((an: boolean) => setBaumAktiv((n) => Math.max(0, n + (an ? 1 : -1))), []);
  const wahl = s.brokers.find((b) => b.id === s.baumBroker) ?? s.brokers.find((b) => b.status === "verbunden") ?? s.brokers[0];
  useEffect(() => { if (wahl && wahl.id !== s.baumBroker) setS((z) => ({ ...z, baumBroker: wahl.id })); }, [wahl, s.baumBroker]);
  const baumId = wahl?.id ?? "", baumVersion = `${wahl?.letzteNachricht ?? 0}`;
  const letzterAbruf = useRef(0);
  useEffect(() => {
    if (!baumAktiv || !baumId) return;
    let weg = false;
    const lade = () => {
      letzterAbruf.current = Date.now();
      ladeBaum(baumId).then((t) => { if (!weg) setS((z) => ({ ...z, topics: t })); }).catch(() => { if (!weg) setS((z) => ({ ...z, topics: [] })); });
    };
    const warte = Math.max(0, 3000 - (Date.now() - letzterAbruf.current));
    const t = setTimeout(lade, warte);
    return () => { weg = true; clearTimeout(t); };
  }, [baumAktiv, baumId, baumVersion]);

  // ---------- Dashboards speichern (verzögert, beim Schließen sofort) ----------
  const speichern = useCallback((d: Dashboard, sofort = false) => {
    const stand = JSON.stringify({ n: d.name, k: d.kacheln, z: d.kennzahlen });
    if (gespeichert.current.get(d.id) === stand) return;
    window.clearTimeout(timer.current.get(d.id));
    const tun = () => {
      gespeichert.current.set(d.id, stand);
      if (sofort) { void fetch(apiUrl(`/api/dashboards/${d.id}`), { method: "PUT", keepalive: true, headers: { "content-type": "application/json" }, body: JSON.stringify({ name: d.name, layout: layoutVon(d) }) }); return; }
      speichereDashboard(d).catch((e) => { gespeichert.current.delete(d.id); fehler(e); });
    };
    if (sofort) tun(); else timer.current.set(d.id, window.setTimeout(tun, 500));
  }, [fehler]);
  useEffect(() => { for (const d of s.dashboards) speichern(d); }, [s.dashboards, speichern]);
  useEffect(() => {
    const zu = () => { for (const d of sRef.current.dashboards) speichern(d, true); };
    addEventListener("pagehide", zu);
    return () => removeEventListener("pagehide", zu);
  }, [speichern]);

  // Zweites Fenster oder Gerät hat Dashboards geändert: beim Zurückkehren abgleichen, eigene noch nicht gespeicherte Änderungen bleiben
  const abgleichen = useCallback(async () => {
    let server: Dashboard[];
    try { server = await ladeDashboards(); } catch { return; }
    const lokal = sRef.current.dashboards;
    const offen = (d: Dashboard) => JSON.stringify({ n: d.name, k: d.kacheln, z: d.kennzahlen }) !== gespeichert.current.get(d.id);
    const neu = server.map((sd) => {
      const l = lokal.find((d) => d.id === sd.id);
      if (l && offen(l)) return l;
      gespeichert.current.set(sd.id, JSON.stringify({ n: sd.name, k: sd.kacheln }));
      return sd;
    });
    if (neu.length === 0) return;
    setS((x) => ({ ...x, dashboards: neu, aktivDashboard: neu.some((d) => d.id === x.aktivDashboard) ? x.aktivDashboard : neu[0].id }));
  }, []);
  useEffect(() => {
    const f = () => { if (document.visibilityState === "visible") void abgleichen(); };
    document.addEventListener("visibilitychange", f); addEventListener("focus", f);
    return () => { document.removeEventListener("visibilitychange", f); removeEventListener("focus", f); };
  }, [abgleichen]);

  const api = useMemo<Api>(() => {
    const reihe = (id: string) => s.reihen.find((r) => r.id === id);
    const dashboard = s.dashboards.find((d) => d.id === s.aktivDashboard) ?? s.dashboards[0];
    const aendereDashboard = (f: (d: Dashboard) => Dashboard) =>
      setS((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === (z.dashboards.find((x) => x.id === z.aktivDashboard) ?? z.dashboards[0])?.id ? f(d) : d)) }));
    const aendereKachel = (kid: string, f: (k: Kachel) => Kachel) => aendereDashboard((d) => ({ ...d, kacheln: d.kacheln.map((k) => (k.id === kid ? f(k) : k)) }));
    const neuesDashboard = async (name: string, kopie?: Dashboard) => {
      try {
        const d = dashboardAusApi(await senden("POST", "/api/dashboards", { name, layout: { ...(kopie?.kennzahlen ? { kennzahlen: kopie.kennzahlen } : {}), kacheln: kopie?.kacheln.map((k) => ({ ...k, id: "k" + Math.random().toString(36).slice(2, 8) })) ?? [] } }));
        gespeichert.current.set(d.id, JSON.stringify({ n: d.name, k: d.kacheln, z: d.kennzahlen }));
        setS((z) => ({ ...z, dashboards: [...z.dashboards, d], aktivDashboard: d.id }));
      } catch (e) { fehler(e); }
    };
    const loescheDashboard = async (id: string) => {
      if (sRef.current.dashboards.length < 2) { melde(T.store.letztesDashboard); return; }
      try {
        window.clearTimeout(timer.current.get(id)); timer.current.delete(id);   // wartendes Speichern verwerfen, sonst 404
        await senden("DELETE", `/api/dashboards/${id}`);
        gespeichert.current.delete(id);
        setS((z) => { const rest = z.dashboards.filter((x) => x.id !== id); return { ...z, dashboards: rest, aktivDashboard: z.aktivDashboard === id ? rest[0].id : z.aktivDashboard }; });
      } catch (e) { fehler(e); }
    };
    const zeichneAuf = async (topic: string, feld?: string, brokerId?: string, art: "momentwert" | "zaehler" = "momentwert") => {
      const bid = brokerId ?? sRef.current.baumBroker;
      const t = sRef.current.topics.find((x) => x.topic === topic && x.broker === bid);
      if (!t) return null;
      if (t.typ === "text" && !feld) { melde(T.store.reinerText); return null; }
      if (t.typ === "json" && !feld) { melde(T.store.jsonFeld); return null; }
      try {
        await senden("POST", "/api/auswahl", { broker_id: +bid, muster: topic, feld: feld ?? "", art });
      } catch (e) { if (!(e instanceof ApiFehler && e.status === 409)) { fehler(e); return null; } }
      let reihen = await neuLaden();
      let neu = reihen.find((x) => x.broker === bid && x.topic === topic && (x.feld ?? "") === (feld ?? ""));
      if (!neu) { melde(T.store.reiheNichtGeladen); return null; }
      if (art === "zaehler" && neu.art !== "zaehler") {   // Reihe gab es schon (z. B. beendet): Art nachziehen
        try { await senden("PATCH", `/api/reihen/${neu.id}`, { art }); reihen = await neuLaden(); neu = reihen.find((x) => x.id === neu!.id) ?? neu; } catch (e) { fehler(e); }
      }
      const kurz = feld ?? topic.split("/").pop() ?? topic;
      melde(art === "zaehler" ? T.store.gestartetZaehler(kurz, T.zaehler.hinweis) : T.store.gestartet(kurz));
      return neu;
    };
    /** Alias = Feld `name` der Reihe; über die PATCH-API, damit meta_manuell greift. Leer setzt den Standardnamen zurück. */
    const setzeAlias = async (reiheId: string, alias: string, bekannt?: Reihe) => {
      const r = bekannt ?? sRef.current.reihen.find((x) => x.id === reiheId); if (!r) return false;
      try {
        await senden("PATCH", `/api/reihen/${reiheId}`, { name: alias.trim() || standardName(r.topic, r.feld) });
        await neuLaden(); melde(alias.trim() ? T.aliasGespeichert : T.aliasZurueck); return true;
      } catch (e) { fehler(e); return false; }
    };
    /** Linienfarbe der Reihe (gilt in allen Diagrammen); null = automatisch. Über PATCH, damit meta_manuell greift. */
    const setzeFarbe = async (reiheId: string, farbe: string | null) => {
      try { await senden("PATCH", `/api/reihen/${reiheId}`, { farbe: farbe ?? "auto" }); await neuLaden(); melde(farbe ? T.farbeGespeichert : T.farbeZurueck); return true; }
      catch (e) { fehler(e); return false; }
    };
    const zeichneMusterAuf = async (muster: string, broker: string) => {
      try { await senden("POST", "/api/auswahl", { broker_id: +broker, muster }); await neuLaden(); return true; }
      catch (e) { fehler(e); return false; }
    };
    /** Legt für jedes Element eine Einzel-Auswahl an (nacheinander; schon vorhandene zählen nicht). Gibt die Zahl neu angelegter zurück. */
    const zeichneListeAuf = async (liste: { topic: string; feld?: string; broker: string }[]) => {
      let neu = 0, fehlt = 0;
      for (const x of liste) {
        try { await senden("POST", "/api/auswahl", { broker_id: +x.broker, muster: x.topic, feld: x.feld ?? "" }); neu++; }
        catch (e) { if (!(e instanceof ApiFehler && e.status === 409)) fehlt++; }
      }
      await neuLaden();
      melde(fehlt ? T.store.reihenAngelegtFehler(neu, fehlt) : T.store.reihenAngelegt(neu));
      return neu;
    };
    const entferneAuswahl = async (id: string) => {
      try { await senden("DELETE", `/api/auswahl/${id}`); await neuLaden(); } catch (e) { fehler(e); }
    };
    const beenden = async (reiheId: string) => {
      const r = sRef.current.reihen.find((x) => x.id === reiheId);
      if (!r?.auswahlId) return;
      if (r.muster && /[+#]/.test(r.muster)) { melde(T.store.gehoertZuMuster(r.muster)); return; }
      await entferneAuswahl(r.auswahlId);
      melde(r.auswahlMehrere ? T.store.musterZeichnetWeiter : T.store.beendet);
    };
    const pausiere = async (reiheId: string) => {
      const r = sRef.current.reihen.find((x) => x.id === reiheId);
      if (!r?.auswahlId) return;
      if (r.auswahlMehrere) { melde(T.store.pausierenDoppelt); return; }
      try {
        await senden("PATCH", `/api/auswahl/${r.auswahlId}`, { aktiv: r.pausiert });
        await neuLaden();
        if (r.muster && /[+#]/.test(r.muster)) melde(T.store.giltFuerMuster(r.muster));
        else if (r.auswahlMehrere) melde(T.store.musterBleibtAktiv);
      } catch (e) { fehler(e); }
    };
    return { s, jetzt, meldungen, melde, set, reihe, dashboard, aendereKachel, aendereDashboard, neuesDashboard, loescheDashboard, zeichneAuf, zeichneMusterAuf, zeichneListeAuf, setzeAlias, setzeFarbe, beenden, entferneAuswahl, pausiere, neuLaden, fehler, baumNutzen };
  }, [s, jetzt, meldungen, melde, set, neuLaden, fehler, baumNutzen]);
  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

/** Hilfen für Komponenten, die den Baum zeigen: hält ihn aktuell, solange sie sichtbar sind. */
export function useBaum() {
  const { baumNutzen } = useStore();
  useEffect(() => { baumNutzen(true); return () => baumNutzen(false); }, [baumNutzen]);
}
/** Ein Muster der Auswahl, das dieses Topic ohne JSON-Feld erfasst. */
export const musterFuer = (auswahl: Auswahl[], broker: string, topic: string, feld?: string) =>
  feld ? undefined : auswahl.find((a) => a.broker === broker && a.aktiv && /[+#]/.test(a.muster) && mqttPasst(a.muster, topic));
