import { useEffect, useState, type DragEvent } from "react";
import { Activity, ChevronLeft, ChevronRight, Euro, GripVertical, MoreHorizontal, Plus, ListTree, RotateCcw } from "lucide-react";
import { useDarstellung } from "./darstellung";
import { useStore, useBaum } from "./store";
import { ZEITRAEUME } from "./zeitraum";
import { ausDatum, blaettern, datumText, fensterFuer, KALENDER, passendeVergleiche, passenderVergleich, RASTER, rasterFuer, VERGLEICHE, verschiebe, type Ebene, type Fenster, type Raster, type Vergleich, type Wahl } from "./fenster";
import { useMenue, type MenuEintrag } from "./menue";
import { Diagramm, einheitIn } from "./Diagramm";
import { teileWert } from "./tiefe";
import { Dialog, Leer, Spark, Status } from "./ui";
import { TopicBaum } from "./TopicBaum";
import { PALETTE, linienFarbe } from "./farbe";
import { FarbDialog } from "./FarbDialog";
import { AliasDialog } from "./AliasDialog";
import { anzeigeName, ohneAlias, topicPfad } from "./alias";
import { T } from "./texte";
import { agentName, csvAdresse, euro, holen, ladeKostenKennzahlen, ladeUebersicht, ladeVerbrauch, type KostenPeriode, type VerbrauchReihe } from "./api";
import { useBalken, useReihenWerte } from "./werte";
import { datum, datumZeit, jahr, monatJahr, wochentagDatum, zahl, zeit, zeitzoneName } from "./zeit";
import { gehe } from "./router";
import type { Dashboard, Darstellung, Kachel, KachelVergleich, Reihe, Uebersicht } from "./types";

/** Der Export kommt vom Server (Zeitstempel in der Zeitzone der Installation); der Browser lädt ihn als Datei. */
function csvExport(k: Kachel, vorhanden: Reihe[], von: number, bis: number, ebene: Ebene) {
  const ids = k.reihen.map((x) => x.reiheId).filter((id) => vorhanden.some((r) => r.id === id));
  if (ids.length === 0) return;
  const a = document.createElement("a"); a.href = csvAdresse(ids, von, bis, k.titel, ebene); a.download = "";
  document.body.appendChild(a); a.click(); a.remove();
}

function NameDialog({ titel, start, ok, zu }: { titel: string; start: string; ok: (n: string) => void; zu: () => void }) {
  const [n, setN] = useState(start);
  return (
    <Dialog titel={titel} offen zu={zu} aktionen={<><button className="knopf" onClick={zu}>{T.abbrechen}</button><button className="knopf knopf-primaer" disabled={!n.trim()} onClick={() => { ok(n.trim()); zu(); }}>{T.a.uebernehmen}</button></>}>
      <label className="feld"><span>{T.a.name}</span><input autoFocus value={n} maxLength={60} onChange={(e) => setN(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && n.trim()) { ok(n.trim()); zu(); } }} /></label>
    </Dialog>
  );
}

/** Kennzahlen eines Dashboards: gewählte Reihen in Anzeigereihenfolge, ohne Wahl die ersten vier Reihen (nur vorhandene, nicht beendete). */
export const wirksameKennzahlen = (d: Dashboard, reihen: Reihe[]): string[] => {
  const ok = reihen.filter((r) => !r.beendet).map((r) => r.id);
  return d.kennzahlen ? d.kennzahlen.filter((id) => ok.includes(id)) : ok.slice(0, 4);
};
interface KennzahlApi { reihe_id: number; zeit: string | null; wert: number | null; gestern: number | null; gestern_zeit: string | null; vergleich?: string; referenz?: number | null; referenz_zeit?: string | null; seit: string | null; auffaellig: boolean; z: number | null; grund: string }
/** Wirksamer Vergleich einer Kachel: null = ohne, true = wie im Dashboard gewählt, sonst fest. */
export const kachelVergleich = (v: KachelVergleich, dashboard: Vergleich): Vergleich | null => (v === false ? null : v === true ? dashboard : v);

/** Kennzahl-Kacheln (Stil Kacheln) beziehungsweise große, dünne Zahlen (Stil Offen): Wert, Vergleich zur gleichen Uhrzeit im gewählten Vergleich
 *  (gestern, vor einer Woche, vor einem Monat, vor einem Jahr), auffällige Abweichung im Akzent;
 *  Zustände ohne Differenz, dafür "seit hh:mm". Reihenfolge per Ziehen, gespeichert im Dashboard (Server). */
function Kennzahlen({ dashboard, rest }: { dashboard: Dashboard; rest: Reihe[] }) {
  const { s, set } = useStore();
  const ids = wirksameKennzahlen(dashboard, rest), schluessel = ids.join(","), vg = s.vergleich;
  const [werte, setWerte] = useState<Record<string, KennzahlApi>>({});
  useEffect(() => {
    if (!schluessel) return;
    let aus = false;
    const lade = () => holen<KennzahlApi[]>(`/api/kennzahlen?reihen=${schluessel}&vergleich=${vg}`).then((l) => { if (!aus) setWerte(Object.fromEntries(l.map((x) => [String(x.reihe_id), x]))); }).catch(() => { /* alte Werte bleiben */ });
    void lade(); const t = window.setInterval(() => void lade(), 60_000);
    return () => { aus = true; window.clearInterval(t); };
  }, [schluessel, vg]);
  const verschiebe = (von: string, nach: string) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== dashboard.id) return d;
    const l = wirksameKennzahlen(d, rest).filter((x) => x !== von), i = l.indexOf(nach);
    l.splice(i < 0 ? l.length : i, 0, von);
    return { ...d, kennzahlen: l };
  }) }));
  if (!ids.length) return null;
  return (
    <div className="kennzahlen" aria-label={T.dash.kennzahlen}>
      {ids.map((id) => {
        const r = rest.find((x) => x.id === id)!, w = werte[id], e = r.einheit ? " " + r.einheit : "";
        const n = s.letzte[id]?.wert ?? w?.wert ?? null, zustand = r.typ === "zustand";
        const text = (x: number | null | undefined) => (x == null ? "–" : zustand ? (x >= 0.5 ? T.a.an : T.a.aus) : zahl(x, 1) + e);
        // Vergleichswert des gewählten Vergleichs (ältere Server ohne „referenz“: gestern)
        const ref = w ? (w.vergleich === vg ? w.referenz ?? null : vg === "vortag" ? w.gestern : null) : null;
        const diff = !zustand && n != null && ref != null ? n - ref : null;
        const diffText = diff == null ? null : `${diff >= 0 ? "+" : "−"}${zahl(Math.abs(diff), 1)}${e}`;
        const meta = zustand ? (w?.seit ? T.dash.seit(zeit(Date.parse(w.seit))) : "") : ref != null ? `${T.vergleich.kennzahl[vg]} ${text(ref)}` : T.vergleich.kennzahlKein[vg];
        return (
          <div key={id} className="kennzahl" data-reihe={id} data-vergleich={vg} data-auffaellig={w?.auffaellig ? "ja" : "nein"} data-zustand={zustand ? "ja" : "nein"} draggable
            onDragStart={(ev) => { ev.dataTransfer.setData("application/x-kennzahl", id); ev.dataTransfer.effectAllowed = "move"; }}
            onDragOver={(ev) => { if (ev.dataTransfer.types.includes("application/x-kennzahl")) ev.preventDefault(); }}
            onDrop={(ev) => { const von = ev.dataTransfer.getData("application/x-kennzahl"); if (von && von !== id) { ev.preventDefault(); verschiebe(von, id); } }}
            title={w?.auffaellig ? T.dash.auffaellig(w.grund) : undefined}>
            <span className="kennzahl-icon" aria-hidden="true"><Activity size={18} /></span>
            <span className="kennzahl-label" title={topicPfad(r)}>{anzeigeName(r)}</span>
            <span className="kennzahl-wert zahl"><Wert t={text(n)} /></span>
            <span className="kennzahl-meta">{diffText && <span className="kennzahl-diff" data-auffaellig={w?.auffaellig ? "ja" : "nein"}>{diffText}</span>}<span>{meta}</span></span>
          </div>
        );
      })}
    </div>
  );
}

/** Kennzahl: Zahl und Einheit getrennt (Einheit klein daneben in der Wirkung Messgerät); sonst sieht der Wert gleich aus. */
const Wert = ({ t }: { t: string }) => { const [z, e] = teileWert(t); return <>{z}{e && <span className="kennzahl-einheit">{e}</span>}</>; };

/** Preis eingerichtet: Zähler mit festem Preis oder Preisreihe (nur dann gibt es Kosten). */
export const hatPreis = (r: Reihe | undefined) => !!r && r.art === "zaehler" && ((r.preisArt === "fest" && r.preisFest != null) || (r.preisArt === "reihe" && r.preisReihe != null));
/** Gesamter Zeitraum der Wahl (Kalenderperiode ganz, frei bis Ende des Bis-Tags), für das automatische Raster der Balken. */
const periodeSpanne = (f: Fenster, w: Wahl) => (f.kalender ? verschiebe(f.von, f.kalender, 1) : w.zeitraum === "frei" && Number.isFinite(ausDatum(w.bis)) ? verschiebe(ausDatum(w.bis), "tag", 1) : f.achsenBis) - f.von;

/** Kosten als Kennzahlen: heute, diese Woche, dieser Monat, dieses Jahr (netto = Kosten minus Ertrag), je gegen denselben Abschnitt im
 *  gewählten Vergleich bis zur gleichen Uhrzeit. Nur, wenn mindestens ein Zähler einen Preis hat. */
function KostenKennzahlen() {
  const { s } = useStore();
  const { stil } = useDarstellung();
  const vg = s.vergleich, preise = s.reihen.filter(hatPreis).map((r) => `${r.id}:${r.preisArt}:${r.preisFest}:${r.preisReihe}:${r.richtung}:${r.preisEinheit}`).join(",");
  const [d, setD] = useState<KostenPeriode[] | null>(null);
  useEffect(() => {
    if (!preise) { setD(null); return; }
    let aus = false;
    const lade = () => ladeKostenKennzahlen(vg).then((x) => { if (!aus) setD(x.reihen.length ? x.perioden : null); }).catch(() => { /* alte Werte bleiben */ });
    void lade(); const t = window.setInterval(() => void lade(), 60_000);
    return () => { aus = true; window.clearInterval(t); };
  }, [vg, preise]);
  if (!d) return null;
  return (
    <section className={"kennzahlen kosten-kennzahlen" + (stil === "glas" ? " panel" : "")} aria-label={T.kosten.titel}>
      {d.map((p) => {
        const mitErtrag = p.ertrag > 0 || p.vergleich.ertrag > 0, diff = p.differenz_netto;
        const rueck = T.kosten.rueck[p.vergleich.rueck] ?? p.vergleich.rueck;
        return (
          <div key={p.periode} className="kennzahl kosten-kennzahl" data-periode={p.periode} data-netto={p.netto} data-vergleich-netto={p.vergleich.netto} data-rueck={p.vergleich.rueck}
            title={T.dash.kostenTitel(T.kosten.perioden[p.periode], euro(p.kosten), mitErtrag ? euro(p.ertrag) : "", `${rueck} ${T.kosten.bisJetzt}`, euro(p.vergleich.netto))}>
            <span className="kennzahl-icon" aria-hidden="true"><Euro size={18} /></span>
            <span className="kennzahl-label">{T.kosten.label[p.periode]}{mitErtrag ? ` (${T.kosten.netto})` : ""}</span>
            <span className="kennzahl-wert zahl"><Wert t={euro(p.netto)} /></span>
            <span className="kennzahl-meta">
              <span className="kennzahl-diff" data-auffaellig="nein">{diff >= 0 ? "+" : "−"}{euro(Math.abs(diff))}</span>
              <span>{rueck} {euro(p.vergleich.netto)}{mitErtrag ? T.dash.mitErtrag(euro(p.ertrag)) : ""}</span>
            </span>
          </div>
        );
      })}
    </section>
  );
}

function KachelAnsicht({ k, index, anzahl, verschiebe }: { k: Kachel; index: number; anzahl: number; verschiebe: (von: string, nach: string) => void }) {
  const { s, jetzt, aendereKachel, set, zeichneAuf, melde, setzeAlias, setzeFarbe } = useStore();
  const menue = useMenue();
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const [umbenennen, setUmbenennen] = useState(false);
  const [aliasId, setAliasId] = useState<string | null>(null);
  const [farbId, setFarbId] = useState<string | null>(null);
  const [ziehtUeber, setZiehtUeber] = useState(false);
  const bis = Math.floor(jetzt / 1000) * 1000;
  const wahl = useWahl(), art = kachelVergleich(k.vergleich, s.vergleich);
  const fenster = fensterFuer(wahl, bis, art);
  const da = (id: string) => !s.geladen || s.reihen.some((r) => r.id === id);
  // Linien laden Rohwerte oder Kennzahlen, Balken Verbrauch/Kosten/Mittel je Rasterabschnitt (Raster wählbar, sonst nach dem Zeitraum)
  const linienIds = k.reihen.filter((x) => (x.art ?? "linie") === "linie").map((x) => x.reiheId).filter(da);
  const balkenIds = k.reihen.filter((x) => (x.art ?? "linie") !== "linie").map((x) => x.reiheId).filter(da);
  const rasterAuto = rasterFuer(periodeSpanne(fenster, wahl));
  const raster: Raster = k.raster && k.raster !== "auto" ? k.raster : rasterAuto;
  const { daten, baender, vergleich: vergleichDaten, ebene, vergleichEbene, geladen: werteGeladen, fehler } = useReihenWerte(linienIds, s.reihen.filter((r) => r.typ === "zustand").map((r) => r.id), bis, wahl, art);
  const balken = useBalken(balkenIds, bis, wahl, art, raster);

  const entferne = () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.aktivDashboard ? { ...d, kacheln: d.kacheln.filter((x) => x.id !== k.id) } : d)) }));
  const schiebe = (delta: number) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== z.aktivDashboard) return d;
    const a = [...d.kacheln], i = a.findIndex((x) => x.id === k.id), j = i + delta;
    if (j < 0 || j >= a.length) return d;
    [a[i], a[j]] = [a[j], a[i]]; return { ...d, kacheln: a };
  }) }));
  const fuegeHinzu = (reiheId: string) => {
    if (k.reihen.some((x) => x.reiheId === reiheId)) { melde(T.dash.reiheSchonDa); return; }
    // Zähler kommen als Balken „Verbrauch“ (empfohlen); die Darstellung lässt sich je Reihe ändern
    const zaehler = s.reihen.find((r) => r.id === reiheId)?.art === "zaehler";
    aendereKachel(k.id, (x) => ({ ...x, reihen: [...x.reihen, { reiheId, farbe: PALETTE[x.reihen.length % PALETTE.length], achse: "auto", glatt: false, ...(zaehler ? { art: "verbrauch" as const } : {}) }] }));
    melde(zaehler ? T.dash.zaehlerHinzu : T.dash.reiheHinzu);
  };

  /** Schalter am Diagramm: Vergleich an (zuletzt gewählte Art, sonst wie im Dashboard) oder aus (die Art bleibt gemerkt). Gespeichert im Dashboard. */
  const schalteVergleich = () => aendereKachel(k.id, (x) => (x.vergleich === false
    ? { ...x, vergleich: x.vergleichZuletzt ?? true }
    : { ...x, vergleich: false, vergleichZuletzt: x.vergleich }));
  const kachelMenue = (): MenuEintrag[] => [
    // Vergleich: aus, wie im Dashboard gewählt, oder fest für diese Kachel; nur Vergleiche, die zum Zeitbereich passen (fenster.ts, passendeVergleiche)
    { label: T.vergleich.ohne, haken: k.vergleich === false, onClick: () => aendereKachel(k.id, (x) => ({ ...x, vergleich: false, ...(x.vergleich !== false ? { vergleichZuletzt: x.vergleich } : {}) })) },
    { label: T.vergleich.wieDashboard(T.vergleich.namen[passenderVergleich(wahl, s.vergleich)]), haken: k.vergleich === true, onClick: () => aendereKachel(k.id, (x) => ({ ...x, vergleich: true })) },
    ...passendeVergleiche(wahl).map((v): MenuEintrag => ({ label: T.vergleich.fest(T.vergleich.namen[v]), haken: k.vergleich === v, onClick: () => aendereKachel(k.id, (x) => ({ ...x, vergleich: v })) })),
    { art: "trenner" },
    // Darstellung aller Reihen: Linie oder Balken (Zähler: Verbrauch, sonst Mittel) oder Kosten-Balken (nur Zähler mit Preis)
    ...(["linie", "verbrauch", "kosten"] as Darstellung[]).filter((d) => d !== "kosten" || k.reihen.some((x) => hatPreis(s.reihen.find((r) => r.id === x.reiheId)))).map((d): MenuEintrag => ({
      label: T.balken.alle[d], haken: k.reihen.length > 0 && k.reihen.every((x) => (x.art ?? "linie") === (d === "kosten" && !hatPreis(s.reihen.find((r) => r.id === x.reiheId)) ? "verbrauch" : d)),
      onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((r) => ({ ...r, art: d === "kosten" && !hatPreis(s.reihen.find((y) => y.id === r.reiheId)) ? "verbrauch" : d })) })),
    })),
    { art: "trenner" },
    { label: T.dash.glaettungAlle, haken: k.reihen.length > 0 && k.reihen.every((r) => r.glatt), onClick: () => aendereKachel(k.id, (x) => { const an = !x.reihen.every((r) => r.glatt); return { ...x, reihen: x.reihen.map((r) => ({ ...r, glatt: an })) }; }) },
    { label: k.breit ? T.dash.schmal : T.dash.breit, onClick: () => aendereKachel(k.id, (x) => ({ ...x, breit: !x.breit })) },
    { art: "trenner" },
    { label: T.dash.csv, onClick: () => csvExport(k, s.reihen, fenster.von, fenster.bis, ebene) },
    { label: T.a.umbenennen, onClick: () => setUmbenennen(true) },
    { label: T.dash.nachVorn, onClick: () => schiebe(-1) },
    { label: T.dash.nachHinten, onClick: () => schiebe(1) },
    { art: "trenner" },
    { label: T.dash.diagrammEntfernen, gefahr: true, onClick: entferne },
  ];
  /** Legendenmenü: Reihe als Kennzahl oben im Dashboard anzeigen oder nicht mehr anzeigen (gespeichert im Dashboard). */
  const kennzahlEintrag = (reiheId: string): MenuEintrag => {
    const dash = s.dashboards.find((x) => x.id === s.aktivDashboard);
    const ist = !!dash && wirksameKennzahlen(dash, s.reihen).includes(reiheId);
    return { label: ist ? T.dash.keineKennzahl : T.dash.alsKennzahl, onClick: () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
      if (d.id !== z.aktivDashboard) return d;
      const bisher = wirksameKennzahlen(d, z.reihen);
      return { ...d, kennzahlen: ist ? bisher.filter((x) => x !== reiheId) : [...bisher, reiheId].slice(0, 8) };
    }) })) };
  };
  const chipMenue = (reiheId: string): MenuEintrag[] => {
    const kr = k.reihen.find((x) => x.reiheId === reiheId)!, r = s.reihen.find((x) => x.id === reiheId), darst = kr.art ?? "linie";
    const setze = (d: Darstellung) => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((y) => (y.reiheId === reiheId ? { ...y, art: d } : y)) }));
    return [
      { label: T.balken.darstellung.linie, haken: darst === "linie", onClick: () => setze("linie") },
      { label: (r?.art === "zaehler" ? T.balken.darstellung.verbrauch : T.dash.balkenMittel) + (r?.art === "zaehler" ? T.balken.empfohlen : ""), haken: darst === "verbrauch", onClick: () => setze("verbrauch") },
      ...(hatPreis(r) ? [{ label: (r?.richtung === "erzeugung" ? T.dash.balkenErtrag : T.balken.darstellung.kosten), haken: darst === "kosten", onClick: () => setze("kosten") }] : []),
      { art: "trenner" },
      { label: T.aliasAendern, onClick: () => setAliasId(reiheId) },
      { label: T.farbeAendern, onClick: () => setFarbId(reiheId) },
      { art: "trenner" },
      { label: T.dash.achseLinks, haken: kr.achse === "links", onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((r) => (r.reiheId === reiheId ? { ...r, achse: "links" } : r)) })) },
      { label: T.dash.achseRechts, haken: kr.achse === "rechts", onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((r) => (r.reiheId === reiheId ? { ...r, achse: "rechts" } : r)) })) },
      { label: T.dash.achseAuto, haken: kr.achse === "auto", onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((r) => (r.reiheId === reiheId ? { ...r, achse: "auto" } : r)) })) },
      { label: T.dash.glaettung, haken: kr.glatt, onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.map((r) => (r.reiheId === reiheId ? { ...r, glatt: !r.glatt } : r)) })) },
      { art: "trenner" },
      kennzahlEintrag(reiheId),
      { art: "trenner" },
      { label: T.dash.ausDiagramm, gefahr: true, onClick: () => aendereKachel(k.id, (x) => ({ ...x, reihen: x.reihen.filter((r) => r.reiheId !== reiheId) })) },
    ];
  };

  /** Aus dem Baum gezogen: vorhandene Reihe einfügen, sonst die Aufzeichnung starten und die neue Reihe einfügen. */
  const beiDrop = async (e: DragEvent) => {
    e.preventDefault(); setZiehtUeber(false);
    const kid = e.dataTransfer.getData("application/x-kachel");
    if (kid) { if (kid !== k.id) verschiebe(kid, k.id); return; }
    const raw = e.dataTransfer.getData("application/x-reihe");
    if (!raw) return;
    const { topic, feld, broker } = JSON.parse(raw) as { topic: string; feld?: string; broker: string };
    let r = s.reihen.find((x) => x.broker === broker && x.topic === topic && x.feld === feld && !x.beendet);
    if (!r) { r = (await zeichneAuf(topic, feld, broker)) ?? undefined; if (!r) return; }
    fuegeHinzu(r.id);
  };
  const verfuegbar = s.reihen.filter((r) => !k.reihen.some((x) => x.reiheId === r.id));

  return (
    <article className="kachel panel" data-kachel-id={k.id} data-breit={k.breit ? "ja" : "nein"} data-ueber={ziehtUeber ? "ja" : "nein"} aria-label={k.titel}
      onDragOver={(e) => { e.preventDefault(); setZiehtUeber(true); }} onDragLeave={() => setZiehtUeber(false)} onDrop={beiDrop}
      onContextMenu={(e) => { if ((e.target as HTMLElement).closest(".chip")) return; menue.zeige(e, T.dash.diagramm(k.titel), kachelMenue()); }}>
      <header className="kachel-kopf">
        <button type="button" className="knopf knopf-icon griff" draggable aria-label={T.dash.verschieben(k.titel)} title={T.dash.ziehen}
          onDragStart={(e) => { e.dataTransfer.setData("application/x-kachel", k.id); e.dataTransfer.effectAllowed = "move"; }}><GripVertical size={16} aria-hidden="true" /></button>
        <h3 className="kachel-titel" title={k.titel}>{k.titel}</h3>
        {art && <span className="marke marke-info" data-vergleich-art={fenster.vergleich}
          title={fenster.angehoben ? T.vergleich.angehoben(T.vergleich.namen[art], T.vergleich.namen[fenster.vergleich]) : undefined}>{T.vergleich.marke(T.vergleich.namen[fenster.vergleich])}</span>}
        {agentName(k.angelegtVon) && <span className="marke marke-info" data-agent={agentName(k.angelegtVon)!} title={k.zweck ? T.a.zweck(k.zweck) : undefined}>{T.a.vonAgent}</span>}
        {k.reihen.length > 0 && (
          <label className="schalter-zeile kachel-vergleich" title={T.vergleich.schalterLang(k.titel)}>
            <button type="button" role="switch" aria-checked={art !== null} aria-label={T.vergleich.schalterLang(k.titel)} className="schalter" data-vergleich-schalter={k.id} onClick={schalteVergleich}><span className="schalter-knopf" /></button>
            <span className="kachel-vergleich-text">{T.vergleich.schalter}</span>
          </label>
        )}
        <button type="button" className="knopf knopf-icon" aria-label={T.dash.menueDiagramm(k.titel)} onClick={(e) => menue.zeigeBei(e.currentTarget, T.dash.diagramm(k.titel), kachelMenue())}><MoreHorizontal size={16} aria-hidden="true" /></button>
      </header>
      {agentName(k.angelegtVon) && k.zweck && <p className="klein agent-zweck">{T.a.agentZweck(agentName(k.angelegtVon)!, k.zweck)}</p>}
      {k.reihen.length === 0
        ? <Leer titel={T.dash.keineReihe} text={T.dash.keineReiheText} />
        : <Diagramm kachel={k} reihen={s.reihen} jetzt={jetzt} fenster={fenster} daten={daten} vergleichDaten={vergleichDaten} baender={baender} ebene={ebene} zoom={zoom} onZoom={setZoom}
            balken={balken.daten} balkenVergleich={balken.vergleich} raster={raster} vergleichEbene={vergleichEbene}
            vergleichGeladen={(linienIds.length === 0 || werteGeladen) && (balkenIds.length === 0 || balken.geladen)} />}
      {(fehler || balken.fehler) && <p className="fehlertext" role="alert">{fehler || balken.fehler}</p>}
      <footer className="kachel-fuss">
        <ul className="chips" aria-label={T.dash.reihenIm}>
          {k.reihen.map((kr) => {
            const r = s.reihen.find((x) => x.id === kr.reiheId); if (!r) return null;
            return (
              <li key={kr.reiheId}>
                <button type="button" className="chip" data-reihe={r.id} title={topicPfad(r)} onClick={(e) => menue.zeigeBei(e.currentTarget, T.dash.reihe(r.name), chipMenue(kr.reiheId))}
                  onContextMenu={(e) => menue.zeige(e, T.dash.reihe(r.name), chipMenue(kr.reiheId))}>
                  <span className="chip-farbe" style={{ background: linienFarbe(kr.farbe, r.farbe) }} data-farbe={linienFarbe(kr.farbe, r.farbe)} aria-hidden="true" />
                  <span>{anzeigeName(r)}{einheitIn(kr, r) ? ` (${einheitIn(kr, r)})` : ""}{(kr.art ?? "linie") !== "linie" && <span className="chip-art" data-art={kr.art}> · {kr.art === "kosten" ? (r.richtung === "erzeugung" ? T.balken.ertrag : T.balken.kosten) : r.art === "zaehler" ? T.balken.verbrauch : T.balken.mittel}</span>}</span>
                </button>
              </li>
            );
          })}
        </ul>
        <div className="kachel-werkzeug">
          {linienIds.length > 0 && ebene !== "roh" && <span className="klein kachel-ebene" data-ebene={ebene} title={T.zeitraum.band}>{T.zeitraum.aufloesung[ebene]}</span>}
          {balkenIds.length > 0 && (
            <select className="auswahl auswahl-raster" aria-label={`${T.balken.raster} ${k.titel}`} title={T.balken.raster} value={k.raster ?? "auto"} onChange={(e) => aendereKachel(k.id, (x) => ({ ...x, raster: e.target.value as Raster | "auto" }))}>
              <option value="auto">{T.balken.rasterAuto(T.balken.je[rasterAuto])}</option>
              {RASTER.map((r) => <option key={r} value={r}>{T.balken.je[r]}</option>)}
            </select>
          )}
          {zoom && <button type="button" className="knopf" onClick={() => setZoom(null)}><RotateCcw size={14} aria-hidden="true" /> {T.dash.zoom(zoom[1] - zoom[0] > 86400e3 ? T.a.vonBis(datumZeit(zoom[0]), datumZeit(zoom[1])) : T.a.vonBis(zeit(zoom[0]), zeit(zoom[1])))}</button>}
          {verfuegbar.length > 0 && (
            <select className="auswahl" aria-label={T.dash.reiheZu(k.titel)} value="" onChange={(e) => { if (e.target.value) fuegeHinzu(e.target.value); }}>
              <option value="">{T.dash.reiheHinzufuegen}</option>
              {verfuegbar.map((r) => <option key={r.id} value={r.id}>{anzeigeName(r)}</option>)}
            </select>
          )}
        </div>
      </footer>
      {farbId && (() => { const r = s.reihen.find((x) => x.id === farbId); return r ? <FarbDialog aktuell={r.farbe} name={anzeigeName(r)} ok={(f) => void setzeFarbe(r.id, f)} zu={() => setFarbId(null)} /> : null; })()}
      {aliasId && (() => { const r = s.reihen.find((x) => x.id === aliasId); return r ? <AliasDialog start={ohneAlias(r) ? "" : r.name} topic={topicPfad(r)} ok={(a) => void setzeAlias(r.id, a)} zu={() => setAliasId(null)} /> : null; })()}
      {umbenennen && <NameDialog titel={T.dash.umbenennenTitel} start={k.titel} ok={(n) => aendereKachel(k.id, (x) => ({ ...x, titel: n }))} zu={() => setUmbenennen(false)} />}
      <span className="sr-only" aria-live="polite">{T.dash.position(index + 1, anzahl)}</span>
    </article>
  );
}

/** Gewählter Zeitraum aus dem Store (Kalenderzeitraum mit Datum der gezeigten Periode, frei mit von und bis). */
export function useWahl(): Wahl {
  const { s } = useStore();
  return s.zeitraum === "frei" ? { zeitraum: "frei", von: s.zvon, bis: s.zbis } : KALENDER[s.zeitraum] ? { zeitraum: s.zeitraum, von: s.zvon } : { zeitraum: s.zeitraum };
}
/** Bezeichnung der gezeigten Periode („Dezember 2026“, „KW 49 2026“, „01.11.2026 bis 30.11.2026“). */
function periodenText(f: Fenster, zeitraum: string): string {
  const k = f.kalender, ende = k ? verschiebe(f.von, k, 1) - 1 : f.bis - 1;
  if (k === "jahr") return jahr(f.von);
  if (k === "monat") return monatJahr(f.von);
  if (k === "tag") return wochentagDatum(f.von);
  if (k === "woche") {
    // ISO-Kalenderwoche: Woche mit dem Donnerstag; Jahr des Donnerstags
    const d = new Date(ausDatum(datumText(verschiebe(f.von, "tag", 3))) + 12 * 3600e3), jan4 = Date.UTC(d.getUTCFullYear(), 0, 4);
    const wo1 = jan4 - ((new Date(jan4).getUTCDay() + 6) % 7) * 86400e3;
    const kw = Math.floor((Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()) - wo1) / (7 * 86400e3)) + 1;
    return T.dash.kw(T.zeitraum.kw(kw, d.getUTCFullYear()), datum(f.von), datum(ende));
  }
  if (zeitraum === "frei") return T.a.vonBis(datum(f.von), datum(ende));
  return T.zeitraum.gleitend[zeitraum] ?? "";
}
/** Zeile unter der Werkzeugleiste: Periode mit Pfeilen (Kalenderzeiträume) oder Datumswähler (frei), Vergleich, Auflösung. */
function Zeitleiste({ jetzt }: { jetzt: number }) {
  const { s, set } = useStore();
  const wahl = useWahl(), f = fensterFuer(wahl, jetzt), kal = f.kalender;
  const zurueck = kal ? blaettern(wahl, jetzt, -1) : null, vor = kal ? blaettern(wahl, jetzt, 1) : null;
  const heute = datumText(jetzt);
  const freiOk = s.zeitraum !== "frei" || (Number.isFinite(ausDatum(s.zvon)) && Number.isFinite(ausDatum(s.zbis)) && s.zvon <= s.zbis && s.zbis <= heute);
  return (
    <div className="zeitleiste" data-zeitraum={s.zeitraum}>
      <div className="zeitleiste-periode">
        {kal && <button type="button" className="knopf knopf-icon" aria-label={T.zeitraum.zurueck[kal]} title={T.zeitraum.zurueck[kal]} disabled={zurueck === null} onClick={() => zurueck !== null && set((x) => ({ ...x, zvon: zurueck }))}><ChevronLeft size={16} aria-hidden="true" /></button>}
        {s.zeitraum === "frei" ? (
          <span className="zeitleiste-frei">
            <label className="feld-inline"><span>{T.zeitraum.von}</span><input type="date" aria-label={T.zeitraum.von} value={s.zvon} max={s.zbis || heute} onChange={(e) => set((x) => ({ ...x, zvon: e.target.value }))} /></label>
            <label className="feld-inline"><span>{T.zeitraum.bis}</span><input type="date" aria-label={T.zeitraum.bis} value={s.zbis} min={s.zvon || undefined} max={heute} onChange={(e) => set((x) => ({ ...x, zbis: e.target.value }))} /></label>
          </span>
        ) : <span className="zeitleiste-text" data-periode={datumText(f.von)} aria-live="polite">{periodenText(f, s.zeitraum)}</span>}
        {kal && <button type="button" className="knopf knopf-icon" aria-label={T.zeitraum.vor[kal]} title={T.zeitraum.vor[kal]} disabled={vor === null} onClick={() => vor !== null && set((x) => ({ ...x, zvon: vor }))}><ChevronRight size={16} aria-hidden="true" /></button>}
        {kal && f.laufend === false && <button type="button" className="knopf" title={T.zeitraum.aktuellLang} onClick={() => set((x) => ({ ...x, zvon: "" }))}>{T.zeitraum.aktuell}</button>}
      </div>
      {!freiOk && <p className="fehlertext" role="alert">{T.zeitraum.freiFehler}</p>}
      <div className="zeitleiste-rechts">
        <label className="feld-inline"><span>{T.vergleich.gruppe}</span>
          <select className="auswahl" aria-label={T.vergleich.gruppe} value={s.vergleich} onChange={(e) => set((x) => ({ ...x, vergleich: e.target.value as Vergleich }))}>
            {VERGLEICHE.map((v) => <option key={v} value={v}>{T.vergleich.namen[v]}</option>)}
          </select>
        </label>
      </div>
    </div>
  );
}

export function Dashboard() {
  const { s, jetzt, dashboard, set, melde, neuesDashboard, loescheDashboard } = useStore();
  const menue = useMenue();
  const [baumOffen, setBaumOffen] = useState(false);
  const [uebersicht, setUebersicht] = useState<Uebersicht[]>([]);
  const takt = Math.floor(jetzt / 10_000);
  useEffect(() => { let weg = false; ladeUebersicht().then((u) => { if (!weg) setUebersicht(u); }).catch(() => {}); return () => { weg = true; }; }, [takt, s.reihen.length]);
  const [dlg, setDlg] = useState<null | { art: "neu" | "name"; id?: string; start: string }>(null);
  const brokerOk = s.brokers.filter((b) => b.status === "verbunden").length;

  const verschiebe = (von: string, nach: string) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== z.aktivDashboard) return d;
    const a = [...d.kacheln], i = a.findIndex((x) => x.id === von), j = a.findIndex((x) => x.id === nach);
    if (i < 0 || j < 0) return d;
    const [x] = a.splice(i, 1); a.splice(j, 0, x); return { ...d, kacheln: a };
  }) }));
  const neueKachel = () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.aktivDashboard ? { ...d, kacheln: [...d.kacheln, { id: "k" + Date.now(), titel: T.dash.neuesDiagramm, breit: false, vergleich: false, reihen: [] }] } : d)) }));
  const tabMenue = (id: string): MenuEintrag[] => {
    const d = s.dashboards.find((x) => x.id === id)!;
    return [
      { label: T.a.umbenennen, onClick: () => setDlg({ art: "name", id, start: d.name }) },
      { label: T.dash.duplizieren, onClick: () => void neuesDashboard(T.dash.kopie(d.name), d) },
      { art: "trenner" },
      { label: T.a.loeschen, gefahr: true, onClick: () => void loescheDashboard(id) },
    ];
  };
  const rest = s.reihen.filter((r) => !r.beendet);
  const { stil } = useDarstellung();
  /** Zeitraum wählen: Kalenderzeiträume beginnen in der laufenden Periode; „Frei“ übernimmt das bisher sichtbare Fenster als Vorschlag. */
  const waehleZeitraum = (id: string) => set((x) => {
    if (id !== "frei") return { ...x, zeitraum: id, zvon: "", zbis: "" };
    if (x.zeitraum === "frei" && x.zvon && x.zbis) return x;
    const f = fensterFuer({ zeitraum: x.zeitraum, von: x.zvon, bis: x.zbis }, jetzt);
    return { ...x, zeitraum: "frei", zvon: datumText(f.von), zbis: datumText(f.bis - 1) };
  });
  const zeile = (r: Reihe) => uebersicht.find((u) => u.reiheId === r.id);
  // Kosten im gewählten Zeitraum je Zähler mit Preis und als Summe (Tabelle unten)
  const tabWahl: Wahl = s.zeitraum === "frei" ? { zeitraum: "frei", von: s.zvon, bis: s.zbis } : KALENDER[s.zeitraum] ? { zeitraum: s.zeitraum, von: s.zvon } : { zeitraum: s.zeitraum };
  const tabFenster = fensterFuer(tabWahl, Math.floor(jetzt / 60_000) * 60_000);
  const preisIds = rest.filter(hatPreis).map((r) => r.id).join(",");
  const [kosten, setKosten] = useState<Record<string, VerbrauchReihe>>({});
  useEffect(() => {
    if (!preisIds) { setKosten({}); return; }
    let weg = false;
    ladeVerbrauch(preisIds.split(","), tabFenster.von, Math.max(tabFenster.bis, tabFenster.von + 1000), "jahr").then((d) => { if (!weg) setKosten(d); }).catch(() => {});
    return () => { weg = true; };
  }, [preisIds, tabFenster.von, tabFenster.bis, s.reihen]);
  const betrag = (id: string) => { const k = kosten[id]; if (!k) return null; return k.richtung === "erzeugung" ? k.summe.ertrag ?? null : k.summe.kosten ?? null; };
  const summeKosten = Object.values(kosten).reduce((a, k) => a + (k.richtung === "bezug" ? k.summe.kosten ?? 0 : 0), 0);
  const summeErtrag = Object.values(kosten).reduce((a, k) => a + (k.richtung === "erzeugung" ? k.summe.ertrag ?? 0 : 0), 0);

  if (!dashboard) return (
    <><div className="seitenkopf"><h1>{T.dash.titel}</h1></div>
      {s.ladefehler ? <Leer titel={T.dash.serverWeg} text={s.ladefehler} /> : <p className="klein" role="status">{T.dash.dashboardsLaden}</p>}</>
  );
  return (
    <>
      <div className="seitenkopf">
        <h1>{T.dash.titel}</h1>
        <div className="status-zeile" role="status">
          <Status art={brokerOk === s.brokers.length && s.brokers.length > 0 ? "ok" : "warn"} text={s.brokers.length ? T.dash.brokerVerbunden(brokerOk, s.brokers.length) : T.dash.keinBroker} />
          {s.geladen && !s.strom && <Status art="warn" text={T.dash.liveWeg} />}
          {s.geladen && s.strom && !s.datenbank && <Status art="warn" text={T.dash.datenbankWeg} />}
          <span className="klein">{T.dash.stand} <span id="stand" className="zahl">{zeit(jetzt)}</span>{T.a.uhr("")}, {zeitzoneName()}</span>
        </div>
      </div>
      {stil !== "glas" && rest.length > 0 && <Kennzahlen dashboard={dashboard} rest={rest} />}
      <KostenKennzahlen />
      <div className="werkzeugleiste">
        <div className="tabs" role="tablist" aria-label={T.dash.gespeicherte}>
          {s.dashboards.map((d) => (
            <button key={d.id} type="button" role="tab" aria-selected={d.id === dashboard.id} className="tab" data-dashboard={d.id} data-agent={agentName(d.angelegtVon) ?? undefined}
              title={agentName(d.angelegtVon) ? T.dash.vonAgentTitel(agentName(d.angelegtVon)!, d.zweck ?? "") : undefined}
              onClick={() => set((z) => ({ ...z, aktivDashboard: d.id }))} onContextMenu={(e) => menue.zeige(e, `${T.dash.titel} ${d.name}`, tabMenue(d.id))}>{d.name}</button>
          ))}
          <button type="button" className="tab tab-neu" aria-label={T.dash.neuesDashboard} onClick={() => setDlg({ art: "neu", start: T.dash.neuesDashboard })}><Plus size={14} aria-hidden="true" /> {T.dash.neu}</button>
        </div>
        <div className="werkzeuge">
          <div className="segment segment-zeitraum" role="radiogroup" aria-label={T.zeitraum.gruppe}>
            {ZEITRAEUME.map((z) => (
              <button key={z.id} type="button" role="radio" aria-checked={s.zeitraum === z.id} className="segment-knopf" data-zeitraum={z.id} onClick={() => waehleZeitraum(z.id)}>{z.label}</button>
            ))}
          </div>
          <label className="schalter-zeile"><button type="button" role="switch" aria-checked={s.live} aria-label={T.dash.liveLang} className="schalter" onClick={() => set((z) => ({ ...z, live: !z.live }))}><span className="schalter-knopf" /></button><span>{T.dash.live}</span></label>
          <button type="button" className="knopf knopf-kopf" aria-pressed={baumOffen} onClick={() => setBaumOffen((o) => !o)}><ListTree size={16} aria-hidden="true" /> {T.dash.topicBaum}</button>
          <button type="button" className="knopf knopf-primaer" onClick={neueKachel}><Plus size={16} aria-hidden="true" /> {T.dash.diagrammHinzu}</button>
        </div>
      </div>

      <Zeitleiste jetzt={jetzt} />
      {agentName(dashboard.angelegtVon) && (
        <p className="klein agent-hinweis" data-agent-dashboard={agentName(dashboard.angelegtVon)!}>
          <span className="marke marke-info">{T.a.vonAgent}</span> {T.dash.agentHinweis(agentName(dashboard.angelegtVon)!, dashboard.zweck ?? "")}
        </p>
      )}
      <div className="dash-raster" data-baum={baumOffen ? "offen" : "zu"}>
        <section className="kacheln" aria-label={T.dash.diagrammeIn(dashboard.name)}>
          {dashboard.kacheln.length === 0
            ? <Leer titel={T.dash.leer} text={T.dash.leerText} />
            : dashboard.kacheln.map((k, i) => <KachelAnsicht key={k.id} k={k} index={i} anzahl={dashboard.kacheln.length} verschiebe={verschiebe} />)}
        </section>
        {baumOffen && (
          <aside className="baum-panel panel" aria-label={T.dash.baumZiehen}>
            <h2>{T.dash.topicBaum}</h2>
            <p className="klein">{T.dash.baumHinweis}</p>
            <TopicBaum kompakt />
          </aside>
        )}
      </div>

      <section className="panel werte" aria-labelledby="werte-titel">
        <h2 id="werte-titel">{T.dash.werteTitel}</h2>
        {rest.length === 0 ? <Leer titel={T.dash.keineReihe} text={T.dash.leerReihenText} aktion={<button className="knopf knopf-primaer" onClick={() => gehe("topics")}>{T.dash.zuTopics}</button>} /> : (
          <div className="tabelle-rahmen">
            <table>
              <thead><tr><th scope="col">{T.dash.spalten.reihe}</th><th scope="col" className="zahl-sp">{T.dash.spalten.wert}</th><th scope="col" className="zahl-sp">{T.dash.spalten.minimum}</th><th scope="col" className="zahl-sp">{T.dash.spalten.maximum}</th><th scope="col" className="zahl-sp">{T.dash.spalten.mittel}</th><th scope="col" className="zahl-sp">{T.dash.spalten.verbrauch}</th><th scope="col" className="zahl-sp" title={periodenText(tabFenster, s.zeitraum)}>{T.kosten.spalte}</th><th scope="col">{T.dash.spalten.verlauf}</th></tr></thead>
              <tbody>
                {rest.map((r) => {
                  const u = zeile(r), e = r.einheit ? " " + r.einheit : "";
                  const letzter = s.letzte[r.id]?.wert ?? u?.letzterWert ?? null;
                  const zu = (n: number | null | undefined) => (n == null ? "–" : r.typ === "zustand" ? (n >= 0.5 ? T.a.an : T.a.aus) : zahl(n, 1) + e);
                  return (
                    <tr key={r.id} data-reihe={r.id} onContextMenu={(ev) => menue.zeige(ev, T.dash.reihe(r.name), [
                      { label: T.dash.metadatenBearbeiten, onClick: () => { localStorage.setItem("mqttstat.metaReihe", r.id); gehe("settings/metadaten"); } },
                      { label: T.dash.zumErsten, onClick: () => { const k = dashboard.kacheln[0]; if (!k || k.reihen.some((x) => x.reiheId === r.id)) { melde(T.dash.keinDiagrammFrei); return; } set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.aktivDashboard ? { ...d, kacheln: d.kacheln.map((kk, i) => (i === 0 ? { ...kk, reihen: [...kk.reihen, { reiheId: r.id, farbe: PALETTE[kk.reihen.length % PALETTE.length], achse: "auto" as const, glatt: false }] } : kk)) } : d)) })); } },
                    ])}>
                      <th scope="row"><span className="reihe-name" title={topicPfad(r)}>{anzeigeName(r)}</span></th>
                      <td className="zahl-sp zahl">{zu(letzter)}</td>
                      <td className="zahl-sp zahl">{zu(u?.minimum)}</td><td className="zahl-sp zahl">{zu(u?.maximum)}</td><td className="zahl-sp zahl">{r.typ === "zustand" ? "" : zu(u?.mittel)}</td>
                      <td className="zahl-sp zahl">{r.art !== "zaehler" ? T.a.nichtAnwendbar : u?.verbrauch != null ? zahl(u.verbrauch, 2) + e : "–"}</td>
                      <td className="zahl-sp zahl" data-kosten={betrag(r.id) ?? ""}>{r.art !== "zaehler" ? T.a.nichtAnwendbar : !hatPreis(r) ? T.kosten.ohne : betrag(r.id) == null ? "–" : (r.richtung === "erzeugung" ? `${T.balken.ertrag} ` : "") + euro(betrag(r.id))}</td>
                      <td className="spark-zelle"><Spark werte={u?.verlauf ?? []} /></td>
                    </tr>
                  );
                })}
              </tbody>
              {preisIds && (
                <tfoot>
                  <tr className="summenzeile" data-summe-kosten={summeKosten} data-summe-ertrag={summeErtrag}>
                    <th scope="row">{T.kosten.summe}</th>
                    <td colSpan={5} className="zahl-sp klein">{T.dash.summeKosten(euro(summeKosten))}{summeErtrag > 0 ? ` · ${T.balken.ertrag} ${euro(summeErtrag)} · ${T.kosten.netto}` : ""}</td>
                    <td className="zahl-sp zahl"><strong>{euro(summeKosten - summeErtrag)}</strong></td>
                    <td />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
        <p className="klein">{T.dash.fuss(datumZeit(jetzt), zeitzoneName())}{preisIds ? ` ${T.kosten.spalte}: ${periodenText(tabFenster, s.zeitraum)}. ${T.kosten.fussnote}` : ""}</p>
      </section>
      {dlg && <NameDialog titel={dlg.art === "neu" ? T.dash.neuesDashboard : T.dash.umbenennenDashboard} start={dlg.start} zu={() => setDlg(null)}
        ok={(n) => (dlg.art === "neu" ? void neuesDashboard(n) : set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === dlg.id ? { ...d, name: n } : d)) })))} />}
    </>
  );
}
