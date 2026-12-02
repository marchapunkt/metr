import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart, type BarSeriesOption, type LineSeriesOption } from "echarts/charts";
import { BrushComponent, DataZoomComponent, GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { Darstellung, Kachel, KachelReihe, Reihe } from "./types";
import { euro, type BalkenZeile, type Band, type Punkte } from "./api";
import { achsenZeit, zahl, zeit as zeitFmt, zeitKurz, datum, datumZeit, wochentagDatum, monatJahr, jahr } from "./zeit";
import { T, useSprache } from "./texte";
import { aufloesen as aufloesenGlobal, linienFarbe } from "./farbe";
import { useTheme } from "./darstellung";
import { abschnittEnde, linkerRand, rasterAnfang, rasterEnde, rasterMitte, type Ebene, type Fenster, type Raster } from "./fenster";
import { anzeigeName, esc, topicPfad } from "./alias";
import { achsenTiefe, linieTiefe, useTiefe } from "./tiefe";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, DataZoomComponent, BrushComponent, CanvasRenderer]);

export const TAG = 86400e3;
/** Einheit einer Reihe im Diagramm: Kosten-Balken in Euro, sonst die Einheit der Reihe. */
export const einheitIn = (kr: KachelReihe, r?: Reihe) => (kr.art === "kosten" ? "€" : r?.einheit ?? "");
/** Achsenzuordnung: die erste Einheit liegt links, jede weitere Einheit bekommt die rechte Achse; „achse“ der Reihe überstimmt. */
export function achsenSeite(kachel: Kachel, reihen: Reihe[]): number[] {
  const einheiten: string[] = [];
  for (const kr of kachel.reihen) { const r = reihen.find((x) => x.id === kr.reiheId); const e = einheitIn(kr, r); if (r && !einheiten.includes(e)) einheiten.push(e); }
  return kachel.reihen.map((kr) => {
    const r = reihen.find((x) => x.id === kr.reiheId);
    if (kr.achse === "links") return 0;
    if (kr.achse === "rechts") return 1;
    return r && einheiten.indexOf(einheitIn(kr, r)) > 0 ? 1 : 0;
  });
}
/** Kopf eines Balkens im Tooltip: der Abschnitt im Raster. */
export function rasterText(t: number, r: Raster): string {
  if (r === "stunde") return T.diagramm.stundeBis(datum(t), zeitKurz(t), zeitKurz(t + 3600e3));
  if (r === "tag") return wochentagDatum(t);
  if (r === "woche") return T.diagramm.woche(datum(t), datum(rasterEnde(t, "woche") - 1));
  return r === "monat" ? monatJahr(t) : jahr(t);
}

/** Echter Zeitpunkt eines Vergleichswerts für Tooltip und Legende, passend zur Auflösung (Tag, Stunde, Rohwert). */
export function vergleichZeitText(t: number, ebene: Ebene): string {
  return ebene === "tag" ? wochentagDatum(t) : ebene === "stunde" ? T.diagramm.stundeBis(datum(t), zeitKurz(t), zeitKurz(t + 3600e3)) : `${datum(t)} ${zeitFmt(t)}`;
}
/** Der Vergleichszeitraum in Worten (echte Daten): Tag mit Wochentag, Monat, Jahr oder von bis. */
export function vergleichZeitraumText(f: Fenster): string {
  const ende = f.gBis - 1;
  if (f.kalender === "tag") return wochentagDatum(f.gVon);
  if (f.kalender === "monat") return monatJahr(f.gVon);
  if (f.kalender === "jahr") return jahr(f.gVon);
  return f.gBis - f.gVon <= 2 * TAG && !f.kalender ? T.a.vonBis(datumZeit(f.gVon), datumZeit(f.gBis)) : T.a.vonBis(datum(f.gVon), datum(ende));
}
/** Vergleichspunkte einer Linie auf der Achse: [Zeit auf der Achse, Wert, echter Zeitpunkt]; Tage ohne Gegenstück und Punkte außerhalb fallen weg. */
export type VglPunkte = [number, number | null, number][];
export function vergleichAufAchse(p: Punkte, f: Fenster, xMin: number, xMax: number): VglPunkte {
  const out: VglPunkte = [];
  for (const [t, v] of p) { const a = f.abbilden(t); if (Number.isFinite(a) && a >= xMin && a <= xMax) out.push([a, v, t]); }
  return out;
}
/** Wert eines Balkens: Kosten in Euro, Zähler Verbrauch, sonst Mittel */
const balkenWert = (darst: Darstellung, r: Reihe) => (z: BalkenZeile) => (darst === "kosten" ? z[2] : r.art === "zaehler" ? z[1] : z[3]);
/** Wert für Tooltip und Legende: Euro, Verbrauch (2 Stellen), Zustand (an/aus bzw. Anteil „ein“), sonst Zahl mit Einheit. */
function wertText(r: Reihe | undefined, ba: string | undefined, v: number | null | undefined, ebene: Ebene): string {
  if (v == null) return "–";
  const e = r?.einheit ? " " + r.einheit : "";
  if (ba === "kosten") return euro(v);
  if (ba) return zahl(v, r?.art === "zaehler" ? 2 : 1) + e;
  if (r?.typ === "zustand") return ebene === "roh" ? (v ? T.a.an : T.a.aus) : `${T.zeitraum.anteilEin} ${prozent(v)}`;
  return zahl(v, 1) + e;
}
/** Differenz im Format der Reihe; Zustände ohne Differenz. */
function differenzText(r: Reihe | undefined, ba: string | undefined, a: number | null | undefined, b: number | null | undefined): string {
  if (r?.typ === "zustand" && !ba) return "";
  const e = r?.einheit ? " " + r.einheit : "";
  return differenz(a, b, (n) => (ba === "kosten" ? euro(n) : zahl(n, ba && r?.art === "zaehler" ? 2 : 1) + e));
}
/** Nächster Punkt zur Zeit t in einer nach Zeit sortierten Liste, höchstens tol entfernt. */
export function naechster<P extends readonly [number, ...unknown[]]>(a: readonly P[], t: number, tol: number): P | undefined {
  let lo = 0, hi = a.length - 1;
  if (hi < 0) return undefined;
  while (lo < hi) { const m = (lo + hi) >> 1; if (a[m][0] < t) lo = m + 1; else hi = m; }
  let best = a[lo];
  if (lo > 0 && Math.abs(a[lo - 1][0] - t) < Math.abs(best[0] - t)) best = a[lo - 1];
  return Math.abs(best[0] - t) <= tol ? best : undefined;
}
const RASTER_HALB: Record<Raster, number> = { stunde: 1800e3, tag: 12 * 3600e3, woche: 3.5 * TAG, monat: 16 * TAG, jahr: 183 * TAG };
/** Differenz aktuell minus Vergleich mit Vorzeichen (−, nicht -), oder "" ohne beide Werte. */
const differenz = (a: number | null | undefined, b: number | null | undefined, fmt: (n: number) => string) =>
  a == null || b == null ? "" : `${a - b >= 0 ? "+" : "−"}${fmt(Math.abs(a - b))}`;

interface P {
  kachel: Kachel; reihen: Reihe[]; jetzt: number; fenster: Fenster; daten: Record<string, Punkte>; vergleichDaten: Record<string, Punkte>; baender: Record<string, Band>;
  ebene: Ebene; zoom: [number, number] | null; onZoom: (z: [number, number] | null) => void;
  /** Balken je Rasterabschnitt (Reihen mit Darstellung Verbrauch oder Kosten) und die des Vergleichszeitraums */
  balken?: Record<string, BalkenZeile[]>; balkenVergleich?: Record<string, BalkenZeile[]>; raster?: Raster;
  /** Auflösung der Vergleichswerte (wie ebene; Rohwerte älter als die Aufbewahrung: Stundenkennzahlen) */
  vergleichEbene?: Ebene | null;
  /** Vergleichswerte sind für die aktuelle Ansicht geladen (erst dann gilt „keine Vergleichsdaten“) */
  vergleichGeladen?: boolean;
}
/** Zustände in Kennzahlen: Anteil „ein“ je Abschnitt als Treppenfläche. Der letzte Abschnitt bekommt einen Endpunkt, damit er seine volle Breite hat. */
const mitEnde = (p: Punkte, ebene: Ebene, bis: number): Punkte => (p.length && ebene !== "roh" ? [...p, [Math.min(abschnittEnde(p[p.length - 1][0], ebene), bis), p[p.length - 1][1]]] : p);
const prozent = (v: number) => `${zahl(v * 100, 0)} %`;

const LEER: Record<string, BalkenZeile[]> = {};
export function Diagramm({ kachel, reihen, jetzt, fenster, daten, vergleichDaten, baender, ebene, zoom, onZoom, balken = LEER, balkenVergleich = LEER, raster = "tag", vergleichEbene = null, vergleichGeladen = true }: P) {
  const theme = useTheme();
  const sprache = useSprache();   // Beschriftung und Zahlenformat im Diagramm folgen der Sprache
  const tiefe = useTiefe();   // Wirkung (data-wirkung): Verlauf, Skala, letzter Wert (tiefe.ts)
  const wurzel = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const onZoomRef = useRef(onZoom); onZoomRef.current = onZoom;
  const seiten = useMemo(() => achsenSeite(kachel, reihen), [kachel, reihen]);
  const bis = Math.floor(Math.min(fenster.bis, jetzt) / 1000) * 1000, von = fenster.von, achsenBis = fenster.achsenBis;
  const mitVergleich = kachel.vergleich !== false;
  const ersterWert = useMemo(() => {
    let m = Infinity;
    for (const kr of kachel.reihen) { const p = daten[kr.reiheId]; if (p && p.length && p[0][0] < m) m = p[0][0]; }
    return m;
  }, [kachel.reihen, daten]);
  const links = linkerRand(von, fenster.laufend ? bis : achsenBis, ersterWert);
  const spanne = Math.max(achsenBis - links, 1);
  const achsenAttr = [...new Set(seiten)].sort().map((s) => (s === 0 ? "links" : "rechts")).join(",");
  const bandZahl = ebene === "roh" ? 0 : kachel.reihen.filter((kr) => (kr.art ?? "linie") === "linie" && (baender[kr.reiheId]?.length ?? 0) > 0).length;
  // Balken: Zahl der Reihen als Balken, Abschnitte der ersten Balkenreihe und ihres Vergleichs, Achsenrand nach den Abschnitten
  const balkenReihen = kachel.reihen.filter((kr) => (kr.art ?? "linie") !== "linie" && reihen.some((r) => r.id === kr.reiheId));
  const balkenErste = balkenReihen.length ? balken[balkenReihen[0].reiheId] ?? [] : [];
  const balkenVgl = balkenReihen.length && mitVergleich ? balkenVergleich[balkenReihen[0].reiheId] ?? [] : [];
  let xMin = links, xMax = achsenBis;
  for (const kr of balkenReihen) for (const z of balken[kr.reiheId] ?? []) { xMin = Math.min(xMin, z[0]); xMax = Math.max(xMax, rasterEnde(z[0], raster)); }
  const vEbene = vergleichEbene ?? ebene;
  // Vergleichswerte auf der Zeitachse des gezeigten Zeitraums: Linien [Achse, Wert, echter Zeitpunkt], Balken [Mitte des Abschnitts, Wert, echter Abschnittsbeginn]
  const vgl = useMemo(() => {
    const linien: Record<string, VglPunkte> = {}, balkenV: Record<string, VglPunkte> = {};
    if (!mitVergleich) return { linien, balkenV };
    for (const kr of kachel.reihen) {
      const r = reihen.find((x) => x.id === kr.reiheId); if (!r) continue;
      const darst = kr.art ?? "linie";
      if (darst === "linie") {
        const p = vergleichDaten[r.id] ?? [];
        linien[r.id] = vergleichAufAchse(r.typ === "zustand" ? mitEnde(p, vEbene, Infinity) : p, fenster, xMin, xMax);
      } else {
        // nur Abschnitte, die im gezeigten Zeitraum liegen (31. Oktober hat im November kein Gegenstück)
        const wert = balkenWert(darst, r);
        balkenV[r.id] = (balkenVergleich[r.id] ?? []).map((z) => [fenster.abbilden(z[0]), wert(z), z[0]] as [number, number | null, number])
          .filter(([t0]) => Number.isFinite(t0) && t0 >= xMin && t0 < xMax).map(([t0, v, o]) => [rasterMitte(t0, raster), v, o] as [number, number | null, number]);
      }
    }
    return { linien, balkenV };
  }, [mitVergleich, kachel.reihen, reihen, vergleichDaten, balkenVergleich, fenster, xMin, xMax, raster, vEbene]);
  const vglPunkte = Object.values(vgl.linien).reduce((a, p) => a + p.length, 0) + Object.values(vgl.balkenV).reduce((a, p) => a + p.filter((x) => x[1] != null).length, 0);

  useEffect(() => {
    if (!wurzel.current) return;
    const c = echarts.init(wurzel.current, undefined, { renderer: "canvas" });
    chart.current = c;
    c.dispatchAction({ type: "takeGlobalCursor", key: "brush", brushOption: { brushType: "lineX", brushMode: "single" } });
    c.on("brushEnd", (e: unknown) => {
      const a = (e as { areas?: { coordRange?: [number, number] }[] }).areas?.[0]?.coordRange;
      c.dispatchAction({ type: "brush", areas: [] });
      if (a && a[1] - a[0] > 1000) onZoomRef.current([Math.round(a[0]), Math.round(a[1])]);
    });
    c.on("dataZoom", () => {
      const o = c.getOption() as { dataZoom?: { startValue?: number; endValue?: number; start?: number; end?: number }[] };
      const z = o.dataZoom?.[0]; if (!z) return;
      if ((z.end ?? 100) - (z.start ?? 0) >= 99.5) onZoomRef.current(null);
      else if (z.startValue != null && z.endValue != null) onZoomRef.current([Math.round(z.startValue), Math.round(z.endValue)]);
    });
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(wurzel.current);
    return () => { ro.disconnect(); c.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const c = chart.current; if (!c) return;
    // Achsen, Gitter und Beschriftung nach der Kartenfläche (30 %), auf der das Diagramm liegt; Linien aus der festen Palette
    const kacheln = theme.endsWith("|kacheln");   // Stil Kacheln: weicher Verlauf unter der Linie, weitere Reihen gestrichelt (Farben bleiben je Reihe)
    const el = wurzel.current ?? document.documentElement, aufloesen = (f: string) => aufloesenGlobal(f, el);
    const text2 = aufloesen("var(--schrift-2)"), linie = aufloesen("var(--rand-1)"), text1 = aufloesen("var(--schrift-1)");
    const einheitenSeite: string[][] = [[], []];
    const serien: LineSeriesOption[] = [];
    const bandJe = new Map<string, Map<number, [number, number]>>();   // Tooltip: Minimum und Maximum je Abschnitt
    const vName = T.vergleich.serie(T.vergleich.namen[fenster.vergleich]);
    const verlauf = (farbe: string, oben: string, unten: string) => ({ color: { type: "linear" as const, x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: farbe.replace(/[\d.]+\)$/, oben) }, { offset: 1, color: farbe.replace(/[\d.]+\)$/, unten) }] } });
    let linienNr = 0;
    const balkenSerien: BarSeriesOption[] = [];
    // Tooltip: Werte je Reihe selbst suchen (nächster Punkt zur Mauszeit). ECharts zeigt bei Achsen-Tooltips nur die Reihen mit Punkt an
    // genau derselben Zeit; aktuelle Werte und Vergleichswerte liegen aber versetzt (andere Messzeiten, andere Fenster).
    const tipp: { id: string; r: Reihe; farbe: string; ba?: string; name: string; akt: [number, number | null][]; vg: VglPunkte }[] = [];
    kachel.reihen.forEach((kr, i) => {
      const r = reihen.find((x) => x.id === kr.reiheId); if (!r) return;
      const s = seiten[i], einheit = einheitIn(kr, r);
      if (einheit && !einheitenSeite[s].includes(einheit)) einheitenSeite[s].push(einheit);
      const farbe = aufloesen(linienFarbe(kr.farbe, r.farbe)), zustand = r.typ === "zustand", kennzahl = ebene !== "roh";
      const darst = kr.art ?? "linie";
      tipp.push({ id: r.id, r, farbe, ba: darst === "linie" ? undefined : darst, name: anzeigeName(r),
        akt: darst === "linie" ? daten[r.id] ?? [] : (balken[r.id] ?? []).map((z) => [rasterMitte(z[0], raster), balkenWert(darst, r)(z)] as [number, number | null]),
        vg: (darst === "linie" ? vgl.linien[r.id] : vgl.balkenV[r.id]) ?? [] });
      if (darst !== "linie") {
        // Balken je Rasterabschnitt: Zähler Verbrauch, sonst zeitgewichtetes Mittel; Kosten in Euro. Farbe der Reihe; der Vergleich blasser daneben.
        const wert = balkenWert(darst, r);
        const gemein = { type: "bar" as const, yAxisIndex: s, barMaxWidth: 40, barGap: "12%", barCategoryGap: "28%", animation: false, emphasis: { disabled: true } };
        const rund = { borderRadius: [3, 3, 0, 0] as [number, number, number, number] };
        // Vergleich links daneben: schwache Fläche mit gestricheltem Umriss in der Farbe der Reihe (aktuell = volle Fläche)
        if (mitVergleich) balkenSerien.push({
          ...gemein, id: kr.reiheId + "-v", name: anzeigeName(r) + " " + vName, z: 2,
          itemStyle: { color: farbe.replace(/[\d.]+\)$/, kacheln ? "0.22)" : "0.18)"), borderColor: farbe, borderWidth: 1.5, borderType: [4, 3], ...rund },
          data: vgl.balkenV[r.id] ?? [],
        });
        balkenSerien.push({
          ...gemein, id: kr.reiheId, name: anzeigeName(r), z: 3, itemStyle: { color: farbe, ...rund },
          data: (balken[r.id] ?? []).map((z) => [rasterMitte(z[0], raster), wert(z)] as [number, number | null]),
        });
        return;
      }
      const band = !zustand && kennzahl ? baender[r.id] ?? [] : [];
      if (band.length) {
        // Weiches Band Minimum bis Maximum hinter der Mittel-Linie: unten unsichtbar, darauf gestapelt die Spanne (stackStrategy all: auch bei negativen Werten)
        bandJe.set(r.id, new Map(band.map(([t, lo, hi]) => [t, [lo, hi]])));
        const gemein = { type: "line" as const, yAxisIndex: s, showSymbol: false, symbol: "none", stack: "band-" + r.id, stackStrategy: "all" as const, animation: false, silent: true, z: 1, smooth: kr.glatt, lineStyle: { width: 0, opacity: 0 }, emphasis: { disabled: true } };
        serien.push({ ...gemein, id: r.id + "-bu", name: "", data: band.map(([t, lo]) => [t, lo]) });
        serien.push({ ...gemein, id: r.id + "-bo", name: "", data: band.map(([t, lo, hi]) => [t, hi - lo]), areaStyle: { color: farbe, opacity: kacheln ? 0.2 : 0.16 } });
      }
      const p = daten[r.id] ?? [];
      serien.push({
        id: kr.reiheId, name: anzeigeName(r), type: "line", yAxisIndex: s, showSymbol: p.length < 20, symbolSize: 6, smooth: kr.glatt && !zustand, step: zustand ? "end" : false, z: 3,
        lineStyle: { width: zustand && kennzahl ? 1 : 2, color: farbe }, itemStyle: { color: farbe }, data: zustand ? mitEnde(p, ebene, bis) : p, sampling: zustand ? undefined : "lttb", animation: false,
        // Zustand in Kennzahlen: Anteil „ein“ als Treppenfläche (je Abschnitt ein Balken ohne Lücke); roh: Zustand 0/1 mit leichter Fläche
        areaStyle: zustand ? { color: farbe, opacity: kennzahl ? 0.32 : 0.12 } : kacheln && !band.length ? verlauf(farbe, "0.28)", "0)") : undefined,
        ...(zustand ? {} : linieTiefe(tiefe, farbe, p, (v) => zahl(v, 1) + (r.einheit ? " " + r.einheit : ""), aufloesen, !band.length)),
      });
      // Stil Kacheln: weitere Reihen gestrichelt, außer mit Vergleich (dann ist gestrichelt dem Vergleich vorbehalten)
      if (kacheln && !zustand && linienNr++ > 0 && !mitVergleich) { const l = serien[serien.length - 1] as LineSeriesOption; l.lineStyle = { ...(l.lineStyle as object), type: "dashed" }; l.areaStyle = undefined; }
      // Vergleich: Farbe der Reihe, gestrichelt, dünner und schwächer; dritte Spalte = echter Zeitpunkt (Tooltip)
      if (mitVergleich) serien.push({
        id: kr.reiheId + "-v", name: anzeigeName(r) + " " + vName, type: "line", yAxisIndex: s, showSymbol: false, smooth: kr.glatt && !zustand, step: zustand ? "end" : false, z: 2,
        lineStyle: { width: 1.5, color: farbe, type: [6, 4], opacity: 0.6 }, itemStyle: { color: farbe, opacity: 0.6 }, emphasis: { disabled: true },
        areaStyle: zustand ? { color: farbe, opacity: 0.06 } : undefined,
        data: vgl.linien[r.id] ?? [], sampling: zustand ? undefined : "lttb", animation: false,
      });
    });
  const ta = achsenTiefe(tiefe, linie, aufloesen("var(--rand-2)"));
  const achse = (s: number) => ({
      // Balken beginnen bei null (sonst täuscht die Höhe, auch zwischen aktuellem und Vergleichsbalken); Linien skalieren auf ihre Werte
      type: "value" as const, position: s === 0 ? ("left" as const) : ("right" as const), scale: !balkenSerien.some((b) => b.yAxisIndex === s), name: einheitenSeite[s].join(", "),
      nameTextStyle: { color: text2, fontSize: 12, align: s === 0 ? ("left" as const) : ("right" as const) },
      axisLabel: { color: text2, fontSize: 12, formatter: (v: number) => zahl(v, Math.abs(v) < 10 && v % 1 ? 1 : 0) },
      splitLine: { show: s === 0, lineStyle: { color: linie } }, axisLine: { show: false }, axisTick: { show: false }, ...ta.y,
    });
    const rechts = seiten.includes(1);
    const alle = [...balkenSerien, ...serien];
    const bereich = zoom ?? null;
    c.setOption({
      animation: false, backgroundColor: "transparent", textStyle: { fontFamily: "inherit" },
      grid: { left: 8, right: (rechts ? 8 : 16) + ta.rechts, top: 28, bottom: 52, containLabel: true },
      xAxis: { type: "time", min: xMin, max: xMax, axisLabel: { color: text2, fontSize: 12, hideOverlap: true, formatter: (v: number) => achsenZeit(v, spanne) }, axisLine: { lineStyle: { color: linie } }, axisTick: { show: false }, splitLine: { show: false }, ...ta.x },
      yAxis: rechts ? [achse(0), achse(1)] : [achse(0)],
      series: alle,
      brush: { xAxisIndex: 0, brushLink: "none", throttleType: "debounce", throttleDelay: 100, brushStyle: { borderWidth: 1, color: aufloesen("var(--akzent-weich)"), borderColor: aufloesen("var(--akzent)") } },
      dataZoom: [
        { type: "inside", xAxisIndex: 0, zoomOnMouseWheel: true, moveOnMouseMove: false, filterMode: "none", ...(bereich ? { startValue: bereich[0], endValue: bereich[1] } : { start: 0, end: 100 }) },
        { type: "slider", xAxisIndex: 0, height: 18, bottom: 6, filterMode: "none", borderColor: linie, backgroundColor: "transparent", fillerColor: aufloesen("var(--akzent-weich)"), handleStyle: { color: aufloesen("var(--akzent)"), borderColor: aufloesen("var(--akzent)") }, moveHandleStyle: { color: aufloesen("var(--akzent)") }, dataBackground: { lineStyle: { color: linie }, areaStyle: { color: linie } }, selectedDataBackground: { lineStyle: { color: aufloesen("var(--akzent)") }, areaStyle: { color: aufloesen("var(--akzent-weich)") } }, textStyle: { color: text2, fontSize: 12 }, labelFormatter: (v: number) => (spanne > 2 * TAG ? datum(v) : zeitFmt(v)), ...(bereich ? { startValue: bereich[0], endValue: bereich[1] } : { start: 0, end: 100 }) },
      ],
      tooltip: {
        trigger: "axis", confine: true, backgroundColor: aufloesen("var(--flaeche-overlay)"), borderColor: linie, textStyle: { color: text1, fontSize: 13 },
        formatter: (ps: unknown) => {
          const t0 = (ps as { axisValue?: number }[])[0]?.axisValue;
          if (t0 == null) return "";
          const mitBalken = tipp.some((x) => x.ba);
          // Kopf nach Auflösung: Tag (Datum), Stunde (Datum und Stundenspanne), Rohwert (Datum und Uhrzeit); Balken: Abschnitt im Raster
          const kopf = mitBalken ? `${rasterText(rasterAnfang(t0, raster), raster)} · ${T.balken.je[raster]}` : vergleichZeitText(t0, ebene);
          const tolLinie = ebene === "tag" ? 0.75 * TAG : ebene === "stunde" ? 2700e3 : Math.max(spanne / 120, 120e3);
          const klein = (inhalt: string, extra = "") => `<div style="font-size:11px;opacity:.75;margin:0 0 2px 18px${extra}">${inhalt}</div>`;
          const zeile = (marke: string, name: string, wert: string, gedaempft = false) =>
            `<div style="display:flex;justify-content:space-between;gap:16px${gedaempft ? ";opacity:.85" : ""}"><span>${marke}${esc(name)}</span><b style="font-variant-numeric:tabular-nums">${esc(wert)}</b></div>`;
          const zeilen: string[] = [];
          for (const x of tipp) {
            const { r, ba } = x, e = r.einheit ? " " + r.einheit : "", tol = ba ? RASTER_HALB[raster] : tolLinie;
            const a = naechster(x.akt, t0, tol), g = mitVergleich ? naechster(x.vg, t0, tol) : undefined;
            if (!a && !g) continue;
            const text = (v: number | null | undefined, eb: Ebene) => (v == null ? "–"
              : ba === "kosten" ? `${r.richtung === "erzeugung" ? T.balken.ertrag : T.balken.kosten} ${euro(v)}`
              : ba ? `${r.art === "zaehler" ? T.balken.verbrauch : T.balken.mittel} ${wertText(r, ba, v, eb)}` : wertText(r, ba, v, eb));
            if (a) {
              zeilen.push(zeile(`<span style="display:inline-block;width:10px;height:10px;margin:0 6px 0 0;border-radius:50%;background:${x.farbe}"></span>`, x.name, text(a[1], ebene)));
              const b = ba ? undefined : bandJe.get(x.id)?.get(a[0]);
              if (b) zeilen.push(klein(`${T.diagramm.min} ${esc(zahl(b[0], 1) + e)} · ${T.diagramm.max} ${esc(zahl(b[1], 1) + e)}`));
              zeilen.push(klein(esc(topicPfad(r)), ";opacity:.65;margin-bottom:4px;max-width:280px;overflow-wrap:anywhere"));
            }
            if (g) {
              // Vergleich: gestrichelte Marke, echter Zeitpunkt (Abschnitt bei Balken) und Differenz aktuell minus Vergleich
              zeilen.push(zeile(`<span style="display:inline-block;width:12px;margin:0 4px 0 0;border-top:2px dashed ${x.farbe};vertical-align:middle"></span>`, `${x.name} ${vName}`, text(g[1], ba ? ebene : vEbene), true));
              const d = a ? differenzText(r, ba, a[1], g[1]) : "";
              zeilen.push(klein(esc(ba ? rasterText(g[2], raster) : vergleichZeitText(g[2], vEbene)) + (d ? ` · ${esc(T.vergleich.differenz)} <b style="font-variant-numeric:tabular-nums">${esc(d)}</b>` : ""), ";margin-bottom:4px"));
            }
          }
          if (!zeilen.length) return "";
          return `<div>${esc(kopf)}</div>${zeilen.join("")}`;
        },
      },
    }, { notMerge: true });
    c.dispatchAction({ type: "takeGlobalCursor", key: "brush", brushOption: { brushType: "lineX", brushMode: "single" } });
  }, [kachel, reihen, seiten, von, links, bis, achsenBis, spanne, zoom, daten, vgl, vEbene, baender, ebene, fenster, mitVergleich, theme, balken, raster, xMin, xMax, sprache, tiefe]);

  // Legende des Vergleichs: je Reihe der Vergleichswert zum letzten aktuellen Wert (echter Zeitpunkt) und die Differenz
  const vName = T.vergleich.namen[fenster.vergleich];
  const eintraege = !mitVergleich ? [] : kachel.reihen.flatMap((kr) => {
    const r = reihen.find((x) => x.id === kr.reiheId); if (!r) return [];
    const darst = kr.art ?? "linie", ba = darst === "linie" ? undefined : darst, farbe = linienFarbe(kr.farbe, r.farbe);
    let akt: number | null = null, ref: VglPunkte[number] | undefined, erste: number | undefined;
    if (darst === "linie") {
      const p = daten[r.id] ?? [], vp = vgl.linien[r.id] ?? [], tRef = p.length ? p[p.length - 1][0] : bis;
      akt = p.length ? p[p.length - 1][1] : null;
      for (let i = vp.length - 1; i >= 0; i--) if (vp[i][0] <= tRef) { ref = vp[i]; break; }
      erste = vp[0]?.[2];
    } else {
      const z = (balken[r.id] ?? []).filter((x) => balkenWert(darst, r)(x) != null).pop(), vp = vgl.balkenV[r.id] ?? [];
      if (z) { akt = balkenWert(darst, r)(z); ref = vp.find((x) => x[0] === rasterMitte(z[0], raster)); }
      else ref = vp[vp.length - 1];
      erste = vp.find((x) => x[1] != null)?.[2];
    }
    const zeitText = (t: number) => (ba ? rasterText(t, raster) : vergleichZeitText(t, vEbene));
    // Vergleichswerte beginnen deutlich nach dem Anfang des Vergleichszeitraums: Aufzeichnung jünger oder Lücke
    const spaet = erste != null && erste > fenster.gVon + Math.max((fenster.gBis - fenster.gVon) * 0.05, 3600e3) ? zeitText(erste) : "";
    return [{ id: r.id, name: anzeigeName(r), farbe, leer: erste == null, wert: ref ? wertText(r, ba, ref[1], ba ? ebene : vEbene) : "", zeit: ref ? zeitText(ref[2]) : "",
      diff: ref ? differenzText(r, ba, akt, ref[1]) : "", spaet }];
  });
  const alleLeer = eintraege.length > 0 && eintraege.every((x) => x.leer);

  const beschreibung = T.diagramm.beschreibung(kachel.titel, kachel.reihen.length, achsenAttr.split(",").map((a) => T.diagramm.achsen[a] ?? a).join(", "));
  return (
    <>
    <div ref={wurzel} className="diagramm" role="img" aria-label={beschreibung} data-achsen={achsenAttr} data-reihen={kachel.reihen.length}
      data-vergleich={mitVergleich ? "ja" : "nein"} data-vergleich-art={mitVergleich ? fenster.vergleich : ""} data-links={links} data-achsen-bis={achsenBis} data-tag={fenster.tag ? "ja" : "nein"}
      data-ebene={ebene} data-band={bandZahl} data-laufend={fenster.laufend ? "ja" : "nein"} data-zoom={zoom ? `${zoom[0]}-${zoom[1]}` : ""}
      data-balken={balkenReihen.length} data-raster={balkenReihen.length ? raster : ""} data-balken-zahl={balkenErste.filter((z) => z[1] != null || z[3] != null).length}
      data-balken-vergleich={balkenVgl.length} data-balken-art={balkenReihen.map((kr) => kr.art).join(",")}
      data-vergleich-punkte={vglPunkte} data-vergleich-angehoben={fenster.angehoben ? "ja" : "nein"} data-vergleich-ebene={mitVergleich ? vEbene : ""} />
    {mitVergleich && (
      <div className="vergleich-legende" data-vergleich-leer={vergleichGeladen && alleLeer ? "ja" : "nein"} aria-label={T.vergleich.legendeLang}>
        <p className="vergleich-kopf">
          <span className="vergleich-strich" aria-hidden="true" />
          <span>{T.vergleich.legende(vName, vergleichZeitraumText(fenster))}</span>
          {fenster.angehoben && fenster.vergleichGewaehlt && <span className="vergleich-zusatz" data-angehoben="ja">{T.vergleich.angehoben(T.vergleich.namen[fenster.vergleichGewaehlt], vName)}</span>}
          {vEbene !== ebene && <span className="vergleich-zusatz" data-vergleich-ebene={vEbene}>{T.vergleich.ausKennzahlen(T.zeitraum.aufloesung[vEbene])}</span>}
        </p>
        {vergleichGeladen && alleLeer
          ? <p className="vergleich-leer" role="status">{T.vergleich.keineDaten(vName, vergleichZeitraumText(fenster))}</p>
          : <ul className="vergleich-eintraege">
              {eintraege.map((x) => (
                <li key={x.id} className="vergleich-eintrag" data-reihe={x.id} data-leer={x.leer ? "ja" : "nein"}>
                  <span className="vergleich-strich" style={{ borderColor: x.farbe }} aria-hidden="true" />
                  <span className="vergleich-name">{x.name}</span>
                  {x.leer ? <span className="vergleich-zusatz">{vergleichGeladen ? T.vergleich.keinWert : T.laden}</span>
                    : <span>{x.zeit && `${x.zeit}: `}<b>{x.wert || "–"}</b>{x.diff && <> · {T.vergleich.differenz} <b data-differenz={x.diff}>{x.diff}</b></>}</span>}
                  {x.spaet && <span className="vergleich-zusatz">{T.vergleich.erstAb(x.spaet)}</span>}
                </li>
              ))}
            </ul>}
      </div>
    )}
    </>
  );
}
