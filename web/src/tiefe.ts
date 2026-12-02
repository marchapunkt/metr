import { useSyncExternalStore } from "react";
import * as echarts from "echarts/core";
import { MarkPointComponent } from "echarts/components";
import { LabelLayout } from "echarts/features";
import type { LineSeriesOption } from "echarts/charts";

echarts.use([MarkPointComponent, LabelLayout]);

/** Wirkung (02.12.2026): Attribut data-wirkung am Wurzelelement (ebenen, material, messgeraet; flach = ohne Zusatz), Wahl in darstellung.ts.
 *  Werte stehen im Designsystem (theme/tiefe-werte.css, Kopie von projects/design-system/stil/tiefe.css), die Regeln in tiefe.css.
 *  Hier nur, was das Diagramm (Canvas) nicht aus CSS lesen kann: Verlauf unter der Linie (Material), Skala und betonter letzter Wert (Messgerät). */
export type Tiefe = "ebenen" | "material" | "messgeraet" | null;

const lesen = (): Tiefe => { const t = document.documentElement.getAttribute("data-wirkung"); return t === "ebenen" || t === "material" || t === "messgeraet" ? t : null; };
const abo = (h: () => void) => { const mo = new MutationObserver(h); mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-wirkung"] }); return () => mo.disconnect(); };
/** Aktuelle Richtung; zeichnet neu, wenn sich das Attribut ändert. */
export const useTiefe = (): Tiefe => useSyncExternalStore(abo, lesen, () => null);

/** Kennzahl als Zahl und Einheit ("21,3 °C" -> ["21,3", " °C"]); der Textinhalt bleibt zusammengesetzt gleich. Ohne Zahl (an/aus, –): alles Zahl. */
export function teileWert(t: string): [string, string] {
  const m = /^(.*\d)([\s\u00a0\u202f]+\D*)$/.exec(t);
  return m ? [m[1], m[2]] : [t, ""];
}

type Aufl = (f: string) => string;
/** Zusatz für die Hauptlinie einer Reihe: b Verlauf unter der Linie (Farbe der Reihe; mit Band etwas schwächer), c Punkt und Wertmarke am letzten Wert in den
 *  Farben des Logos (Marken weichen einander senkrecht aus). */
export function linieTiefe(tiefe: Tiefe, farbe: string, p: [number, number][], text: (v: number) => string, aufl: Aufl, ohneBand: boolean): Partial<LineSeriesOption> {
  if (tiefe === "material") {
    const oben = ohneBand ? 0.26 : 0.18;
    const mit = (al: number) => farbe.replace(/^rgba?\(([^)]+?)(,\s*[\d.]+)?\)$/, (_, c: string) => `rgba(${c.split(",").slice(0, 3).join(",")},${al})`);
    return { areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: mit(oben) }, { offset: 0.7, color: mit(0.05) }, { offset: 1, color: mit(0) }] } } };
  }
  if (tiefe === "messgeraet" && p.length) {
    const letzt = p[p.length - 1];
    return {
      labelLayout: { moveOverlap: "shiftY" },
      markPoint: { silent: true, animation: false, symbol: "circle", symbolSize: 9, data: [{ name: "letzter Wert", coord: letzt, value: letzt[1] }],
        itemStyle: { color: farbe, borderColor: aufl("var(--logo-grund)"), borderWidth: 2 }, label: { show: false } },
      endLabel: { show: true, formatter: () => text(letzt[1]), color: aufl("var(--logo)"), backgroundColor: aufl("var(--logo-grund)"), borderColor: farbe, borderWidth: 1,
        padding: [3, 6], borderRadius: 4, fontFamily: "JetBrains Mono Variable, ui-monospace, monospace", fontSize: 11, fontWeight: 600, align: "right", verticalAlign: "bottom", offset: [-4, -10] },
    };
  }
  return {};
}
/** Achsen im Messgerät (c): Skalenstriche außen an Zeit- und Wertachse, feine Zwischenstriche (die Wertmarke steht innen über dem letzten Punkt; rechts etwas Luft). */
export function achsenTiefe(tiefe: Tiefe, linie: string, rand2: string) {
  if (tiefe !== "messgeraet") return { x: {}, y: {}, rechts: 0 };
  return {
    x: { axisTick: { show: true, length: 6, lineStyle: { color: rand2 } }, minorTick: { show: true, splitNumber: 4, length: 3, lineStyle: { color: linie } } },
    y: { axisTick: { show: true, length: 5, inside: false, lineStyle: { color: rand2 } }, minorTick: { show: true, splitNumber: 5, length: 3, lineStyle: { color: linie } }, axisLine: { show: true, lineStyle: { color: linie } } },
    rechts: 10,   // Luft rechts: Punkt am letzten Wert und Wertmarke bleiben ganz in der Zeichenfläche
  };
}
