import { useSyncExternalStore } from "react";
import * as echarts from "echarts/core";
import { MarkPointComponent } from "echarts/components";
import { LabelLayout } from "echarts/features";
import type { LineSeriesOption } from "echarts/charts";

echarts.use([MarkPointComponent, LabelLayout]);

/** Finish (02.12.2026): attribute data-finish on the root element (layers, material, instrument; flat = no addition), choice in appearance.ts.
 *  Values are in the design system (theme/depth-values.css, copy of projects/design-system/style/depth.css), rules in depth.css.
 *  Only what the chart (canvas) cannot read from CSS is here: gradient under the line (material), scale and emphasized last value (measuring instrument). */
export type Depth = "layers" | "material" | "instrument" | null;

const read = (): Depth => { const t = document.documentElement.getAttribute("data-finish"); return t === "layers" || t === "material" || t === "instrument" ? t : null; };
const subscription = (h: () => void) => { const mo = new MutationObserver(h); mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-finish"] }); return () => mo.disconnect(); };
/** Current direction; redraws when the attribute changes. */
export const useDepth = (): Depth => useSyncExternalStore(subscription, read, () => null);

/** Metric as number and unit ("21,3 °C" -> ["21,3", " °C"]); the text content stays the same when joined. Without a number (on/off, –): all of it is the number. */
export function splitValue(t: string): [string, string] {
  const m = /^(.*\d)([\s\u00a0\u202f]+\D*)$/.exec(t);
  return m ? [m[1], m[2]] : [t, ""];
}

type ResolveFn = (f: string) => string;
/** Addition for the main line of a series: b gradient under the line (color of the series; slightly weaker with a band), c dot and value marker at the last value in the
 *  logo colors (markers avoid each other vertically). */
export function lineDepth(depth: Depth, color: string, p: [number, number][], text: (v: number) => string, resolveFn: ResolveFn, withoutBand: boolean): Partial<LineSeriesOption> {
  if (depth === "material") {
    const top = withoutBand ? 0.26 : 0.18;
    const mit = (al: number) => color.replace(/^rgba?\(([^)]+?)(,\s*[\d.]+)?\)$/, (_, c: string) => `rgba(${c.split(",").slice(0, 3).join(",")},${al})`);
    return { areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: mit(top) }, { offset: 0.7, color: mit(0.05) }, { offset: 1, color: mit(0) }] } } };
  }
  if (depth === "instrument" && p.length) {
    const last = p[p.length - 1];
    return {
      labelLayout: { moveOverlap: "shiftY" },
      markPoint: { silent: true, animation: false, symbol: "circle", symbolSize: 9, data: [{ name: "letzter Wert", coord: last, value: last[1] }],
        itemStyle: { color: color, borderColor: resolveFn("var(--logo-base)"), borderWidth: 2 }, label: { show: false } },
      endLabel: { show: true, formatter: () => text(last[1]), color: resolveFn("var(--logo)"), backgroundColor: resolveFn("var(--logo-base)"), borderColor: color, borderWidth: 1,
        padding: [3, 6], borderRadius: 4, fontFamily: "JetBrains Mono Variable, ui-monospace, monospace", fontSize: 11, fontWeight: 600, align: "right", verticalAlign: "bottom", offset: [-4, -10] },
    };
  }
  return {};
}
/** Axes in measuring instrument (c): scale ticks outside on time and value axis, fine minor ticks (the value marker sits inside above the last point; some room on the right). */
export function axisDepth(depth: Depth, line: string, edge2: string) {
  if (depth !== "instrument") return { x: {}, y: {}, right: 0 };
  return {
    x: { axisTick: { show: true, length: 6, lineStyle: { color: edge2 } }, minorTick: { show: true, splitNumber: 4, length: 3, lineStyle: { color: line } } },
    y: { axisTick: { show: true, length: 5, inside: false, lineStyle: { color: edge2 } }, minorTick: { show: true, splitNumber: 5, length: 3, lineStyle: { color: line } }, axisLine: { show: true, lineStyle: { color: line } } },
    right: 10,   // room on the right: dot at the last value and value marker stay fully inside the plot area
  };
}
