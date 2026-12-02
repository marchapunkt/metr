import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart, type BarSeriesOption, type LineSeriesOption } from "echarts/charts";
import { BrushComponent, DataZoomComponent, GridComponent, TooltipComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { Appearance, Tile, TileSeries, Series } from "./types";
import { euro, type BarRow, type Band, type Points } from "./api";
import { axisTime, number, time as timeFmt, timeShort, date, dateTime, weekdayDate, monthYear, year } from "./time";
import { T, useLanguage } from "./i18n";
import { resolve as resolveGlobal, lineColor } from "./color";
import { useTheme } from "./appearance";
import { sectionEnd, leftEdge, intervalStart, intervalEnd, intervalMiddle, type Level, type TimeWindow, type Interval } from "./window";
import { displayName, esc, topicPath } from "./alias";
import { axisDepth, lineDepth, useDepth } from "./depth";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, DataZoomComponent, BrushComponent, CanvasRenderer]);

export const DAY = 86400e3;
/** Unit of a series in the chart: cost bars in euro, otherwise the unit of the series. */
export const unitIn = (kr: TileSeries, r?: Series) => (kr.kind === "cost" ? "€" : r?.unit ?? "");
/** Axis assignment: the first unit goes left, every further unit gets the right axis; the series' "axis" overrides. */
export function axisSide(tile: Tile, seriesList: Series[]): number[] {
  const units: string[] = [];
  for (const kr of tile.seriesList) { const r = seriesList.find((x) => x.id === kr.seriesId); const e = unitIn(kr, r); if (r && !units.includes(e)) units.push(e); }
  return tile.seriesList.map((kr) => {
    const r = seriesList.find((x) => x.id === kr.seriesId);
    if (kr.axis === "left") return 0;
    if (kr.axis === "right") return 1;
    return r && units.indexOf(unitIn(kr, r)) > 0 ? 1 : 0;
  });
}
/** Header of a bar in the tooltip: the section in the grid. */
export function intervalText(t: number, r: Interval): string {
  if (r === "hour") return T.chart.hourEnd(date(t), timeShort(t), timeShort(t + 3600e3));
  if (r === "day") return weekdayDate(t);
  if (r === "week") return T.chart.week(date(t), date(intervalEnd(t, "week") - 1));
  return r === "month" ? monthYear(t) : year(t);
}

/** Real time of a comparison value for tooltip and legend, matching the resolution (day, hour, raw value). */
export function comparisonTimeText(t: number, level: Level): string {
  return level === "day" ? weekdayDate(t) : level === "hour" ? T.chart.hourEnd(date(t), timeShort(t), timeShort(t + 3600e3)) : `${date(t)} ${timeFmt(t)}`;
}
/** The comparison range in words (real data): day with weekday, month, year or from to. */
export function comparisonRangeText(f: TimeWindow): string {
  const endAt = f.gEnd - 1;
  if (f.calendar === "day") return weekdayDate(f.gStart);
  if (f.calendar === "month") return monthYear(f.gStart);
  if (f.calendar === "year") return year(f.gStart);
  return f.gEnd - f.gStart <= 2 * DAY && !f.calendar ? T.a.startEnd(dateTime(f.gStart), dateTime(f.gEnd)) : T.a.startEnd(date(f.gStart), date(endAt));
}
/** Comparison points of a line on the axis: [time on the axis, value, real time]; days without a counterpart and points outside are dropped. */
export type ComparisonPoints = [number, number | null, number][];
export function comparisonOnAxis(p: Points, f: TimeWindow, xMin: number, xMax: number): ComparisonPoints {
  const out: ComparisonPoints = [];
  for (const [t, v] of p) { const a = f.map(t); if (Number.isFinite(a) && a >= xMin && a <= xMax) out.push([a, v, t]); }
  return out;
}
/** Value of a bar: cost in euro, counter consumption, otherwise mean */
const barValue = (appearance: Appearance, r: Series) => (z: BarRow) => (appearance === "cost" ? z[2] : r.kind === "counter" ? z[1] : z[3]);
/** Value for tooltip and legend: euro, consumption (2 decimals), state (on/off or share "on"), otherwise number with unit. */
function valueText(r: Series | undefined, ba: string | undefined, v: number | null | undefined, level: Level): string {
  if (v == null) return "–";
  const e = r?.unit ? " " + r.unit : "";
  if (ba === "cost") return euro(v);
  if (ba) return number(v, r?.kind === "counter" ? 2 : 1) + e;
  if (r?.type === "state") return level === "raw" ? (v ? T.a.on : T.a.off) : `${T.range.shareOn} ${percent(v)}`;
  return number(v, 1) + e;
}
/** Difference in the format of the series; states have no difference. */
function differenceText(r: Series | undefined, ba: string | undefined, a: number | null | undefined, b: number | null | undefined): string {
  if (r?.type === "state" && !ba) return "";
  const e = r?.unit ? " " + r.unit : "";
  return difference(a, b, (n) => (ba === "cost" ? euro(n) : number(n, ba && r?.kind === "counter" ? 2 : 1) + e));
}
/** Nearest point to time t in a list sorted by time, at most tol away. */
export function following<P extends readonly [number, ...unknown[]]>(a: readonly P[], t: number, tol: number): P | undefined {
  let lo = 0, hi = a.length - 1;
  if (hi < 0) return undefined;
  while (lo < hi) { const m = (lo + hi) >> 1; if (a[m][0] < t) lo = m + 1; else hi = m; }
  let best = a[lo];
  if (lo > 0 && Math.abs(a[lo - 1][0] - t) < Math.abs(best[0] - t)) best = a[lo - 1];
  return Math.abs(best[0] - t) <= tol ? best : undefined;
}
const INTERVAL_HALF: Record<Interval, number> = { hour: 1800e3, day: 12 * 3600e3, week: 3.5 * DAY, month: 16 * DAY, year: 183 * DAY };
/** Difference current minus comparison with sign (−, not -), or "" without both values. */
const difference = (a: number | null | undefined, b: number | null | undefined, fmt: (n: number) => string) =>
  a == null || b == null ? "" : `${a - b >= 0 ? "+" : "−"}${fmt(Math.abs(a - b))}`;

interface P {
  tile: Tile; seriesList: Series[]; now: number; timeWindow: TimeWindow; data: Record<string, Points>; comparisonData: Record<string, Points>; bands: Record<string, Band>;
  level: Level; zoom: [number, number] | null; onZoom: (z: [number, number] | null) => void;
  /** Bars per grid section (series with appearance consumption or cost) and those of the comparison range */
  bar?: Record<string, BarRow[]>; barComparison?: Record<string, BarRow[]>; interval?: Interval;
  /** Resolution of the comparison values (like level; raw values older than retention: hourly metrics) */
  comparisonLevel?: Level | null;
  /** Comparison values are loaded for the current view (only then "no comparison data" applies) */
  comparisonLoaded?: boolean;
}
/** States in metrics: share "on" per section as a step area. The last section gets an end point so it has its full width. */
const withEnd = (p: Points, level: Level, end: number): Points => (p.length && level !== "raw" ? [...p, [Math.min(sectionEnd(p[p.length - 1][0], level), end), p[p.length - 1][1]]] : p);
const percent = (v: number) => `${number(v * 100, 0)} %`;

const EMPTY: Record<string, BarRow[]> = {};
export function Chart({ tile, seriesList, now, timeWindow, data, comparisonData, bands, level, zoom, onZoom, bar = EMPTY, barComparison = EMPTY, interval = "day", comparisonLevel = null, comparisonLoaded = true }: P) {
  const theme = useTheme();
  const language = useLanguage();   // label and number format in the chart follow the language
  const depth = useDepth();   // finish (data-finish): gradient, scale, last value (depth.ts)
  const root = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const onZoomRef = useRef(onZoom); onZoomRef.current = onZoom;
  const pages = useMemo(() => axisSide(tile, seriesList), [tile, seriesList]);
  const end = Math.floor(Math.min(timeWindow.end, now) / 1000) * 1000, start = timeWindow.start, axisEnd = timeWindow.axisEnd;
  const withComparison = tile.comparison !== false;
  const firstValue = useMemo(() => {
    let m = Infinity;
    for (const kr of tile.seriesList) { const p = data[kr.seriesId]; if (p && p.length && p[0][0] < m) m = p[0][0]; }
    return m;
  }, [tile.seriesList, data]);
  const left = leftEdge(start, timeWindow.running ? end : axisEnd, firstValue);
  const span = Math.max(axisEnd - left, 1);
  const axisAttr = [...new Set(pages)].sort().map((s) => (s === 0 ? "left" : "right")).join(",");
  const bandCount = level === "raw" ? 0 : tile.seriesList.filter((kr) => (kr.kind ?? "line") === "line" && (bands[kr.seriesId]?.length ?? 0) > 0).length;
  // Bars: number of series as bars, sections of the first bar series and its comparison, axis margin after the sections
  const barSeries = tile.seriesList.filter((kr) => (kr.kind ?? "line") !== "line" && seriesList.some((r) => r.id === kr.seriesId));
  const barFirst = barSeries.length ? bar[barSeries[0].seriesId] ?? [] : [];
  const barCmp = barSeries.length && withComparison ? barComparison[barSeries[0].seriesId] ?? [] : [];
  let xMin = left, xMax = axisEnd;
  for (const kr of barSeries) for (const z of bar[kr.seriesId] ?? []) { xMin = Math.min(xMin, z[0]); xMax = Math.max(xMax, intervalEnd(z[0], interval)); }
  const vLevel = comparisonLevel ?? level;
  // Comparison values on the time axis of the shown range: lines [axis, value, real time], bars [middle of the section, value, real start of the section]
  const cmp = useMemo(() => {
    const lines: Record<string, ComparisonPoints> = {}, barPrev: Record<string, ComparisonPoints> = {};
    if (!withComparison) return { lines, barPrev };
    for (const kr of tile.seriesList) {
      const r = seriesList.find((x) => x.id === kr.seriesId); if (!r) continue;
      const appearance = kr.kind ?? "line";
      if (appearance === "line") {
        const p = comparisonData[r.id] ?? [];
        lines[r.id] = comparisonOnAxis(r.type === "state" ? withEnd(p, vLevel, Infinity) : p, timeWindow, xMin, xMax);
      } else {
        // only sections that lie in the shown range (31 October has no counterpart in November)
        const value = barValue(appearance, r);
        barPrev[r.id] = (barComparison[r.id] ?? []).map((z) => [timeWindow.map(z[0]), value(z), z[0]] as [number, number | null, number])
          .filter(([t0]) => Number.isFinite(t0) && t0 >= xMin && t0 < xMax).map(([t0, v, o]) => [intervalMiddle(t0, interval), v, o] as [number, number | null, number]);
      }
    }
    return { lines, barPrev };
  }, [withComparison, tile.seriesList, seriesList, comparisonData, barComparison, timeWindow, xMin, xMax, interval, vLevel]);
  const comparisonPoints = Object.values(cmp.lines).reduce((a, p) => a + p.length, 0) + Object.values(cmp.barPrev).reduce((a, p) => a + p.filter((x) => x[1] != null).length, 0);

  useEffect(() => {
    if (!root.current) return;
    const c = echarts.init(root.current, undefined, { renderer: "canvas" });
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
    ro.observe(root.current);
    return () => { ro.disconnect(); c.dispose(); chart.current = null; };
  }, []);

  useEffect(() => {
    const c = chart.current; if (!c) return;
    // Axes, grid and labels follow the card surface (30 %) the chart sits on; lines from the fixed palette
    const tiles = theme.endsWith("|tiles");   // style tiles: soft gradient under the line, further series dashed (colors stay per series)
    const el = root.current ?? document.documentElement, resolve = (f: string) => resolveGlobal(f, el);
    const text2 = resolve("var(--text-2)"), line = resolve("var(--edge-1)"), text1 = resolve("var(--text-1)");
    const unitsPage: string[][] = [[], []];
    const series: LineSeriesOption[] = [];
    const bandJe = new Map<string, Map<number, [number, number]>>();   // tooltip: minimum and maximum per section
    const vName = T.comparison.series(T.comparison.names[timeWindow.comparison]);
    const history = (color: string, top: string, bottom: string) => ({ color: { type: "linear" as const, x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: color.replace(/[\d.]+\)$/, top) }, { offset: 1, color: color.replace(/[\d.]+\)$/, bottom) }] } });
    let lineNo = 0;
    const barSeriesOptions: BarSeriesOption[] = [];
    // Tooltip: look up values per series ourselves (nearest point to the mouse time). ECharts shows only series with a point at exactly
    // the same time for axis tooltips; current and comparison values are offset though (different measurement times, different windows).
    const tip: { id: string; r: Series; color: string; ba?: string; name: string; current: [number, number | null][]; vg: ComparisonPoints }[] = [];
    tile.seriesList.forEach((kr, i) => {
      const r = seriesList.find((x) => x.id === kr.seriesId); if (!r) return;
      const s = pages[i], unit = unitIn(kr, r);
      if (unit && !unitsPage[s].includes(unit)) unitsPage[s].push(unit);
      const color = resolve(lineColor(kr.color, r.color)), state = r.type === "state", metric = level !== "raw";
      const appearance = kr.kind ?? "line";
      tip.push({ id: r.id, r, color, ba: appearance === "line" ? undefined : appearance, name: displayName(r),
        current: appearance === "line" ? data[r.id] ?? [] : (bar[r.id] ?? []).map((z) => [intervalMiddle(z[0], interval), barValue(appearance, r)(z)] as [number, number | null]),
        vg: (appearance === "line" ? cmp.lines[r.id] : cmp.barPrev[r.id]) ?? [] });
      if (appearance !== "line") {
        // Bars per grid section: counter consumption, otherwise time-weighted mean; cost in euro. Color of the series; the comparison paler next to it.
        const value = barValue(appearance, r);
        const common = { type: "bar" as const, yAxisIndex: s, barMaxWidth: 40, barGap: "12%", barCategoryGap: "28%", animation: false, emphasis: { disabled: true } };
        const rounded = { borderRadius: [3, 3, 0, 0] as [number, number, number, number] };
        // Comparison to the left: weak fill with dashed outline in the series color (current = full fill)
        if (withComparison) barSeriesOptions.push({
          ...common, id: kr.seriesId + "-v", name: displayName(r) + " " + vName, z: 2,
          itemStyle: { color: color.replace(/[\d.]+\)$/, tiles ? "0.22)" : "0.18)"), borderColor: color, borderWidth: 1.5, borderType: [4, 3], ...rounded },
          data: cmp.barPrev[r.id] ?? [],
        });
        barSeriesOptions.push({
          ...common, id: kr.seriesId, name: displayName(r), z: 3, itemStyle: { color: color, ...rounded },
          data: (bar[r.id] ?? []).map((z) => [intervalMiddle(z[0], interval), value(z)] as [number, number | null]),
        });
        return;
      }
      const band = !state && metric ? bands[r.id] ?? [] : [];
      if (band.length) {
        // Soft band minimum to maximum behind the mean line: invisible at the bottom, the span stacked on top (stackStrategy all: also with negative values)
        bandJe.set(r.id, new Map(band.map(([t, lo, hi]) => [t, [lo, hi]])));
        const common = { type: "line" as const, yAxisIndex: s, showSymbol: false, symbol: "none", stack: "band-" + r.id, stackStrategy: "all" as const, animation: false, silent: true, z: 1, smooth: kr.smooth, lineStyle: { width: 0, opacity: 0 }, emphasis: { disabled: true } };
        series.push({ ...common, id: r.id + "-bu", name: "", data: band.map(([t, lo]) => [t, lo]) });
        series.push({ ...common, id: r.id + "-bo", name: "", data: band.map(([t, lo, hi]) => [t, hi - lo]), areaStyle: { color: color, opacity: tiles ? 0.2 : 0.16 } });
      }
      const p = data[r.id] ?? [];
      series.push({
        id: kr.seriesId, name: displayName(r), type: "line", yAxisIndex: s, showSymbol: p.length < 20, symbolSize: 6, smooth: kr.smooth && !state, step: state ? "end" : false, z: 3,
        lineStyle: { width: state && metric ? 1 : 2, color: color }, itemStyle: { color: color }, data: state ? withEnd(p, level, end) : p, sampling: state ? undefined : "lttb", animation: false,
        // State in metrics: share "on" as a step area (one bar per section without gap); raw: state 0/1 with light fill
        areaStyle: state ? { color: color, opacity: metric ? 0.32 : 0.12 } : tiles && !band.length ? history(color, "0.28)", "0)") : undefined,
        ...(state ? {} : lineDepth(depth, color, p, (v) => number(v, 1) + (r.unit ? " " + r.unit : ""), resolve, !band.length)),
      });
      // Style tiles: further series dashed, except with a comparison (then dashed is reserved for the comparison)
      if (tiles && !state && lineNo++ > 0 && !withComparison) { const l = series[series.length - 1] as LineSeriesOption; l.lineStyle = { ...(l.lineStyle as object), type: "dashed" }; l.areaStyle = undefined; }
      // Comparison: color of the series, dashed, thinner and weaker; third column = real time (tooltip)
      if (withComparison) series.push({
        id: kr.seriesId + "-v", name: displayName(r) + " " + vName, type: "line", yAxisIndex: s, showSymbol: false, smooth: kr.smooth && !state, step: state ? "end" : false, z: 2,
        lineStyle: { width: 1.5, color: color, type: [6, 4], opacity: 0.6 }, itemStyle: { color: color, opacity: 0.6 }, emphasis: { disabled: true },
        areaStyle: state ? { color: color, opacity: 0.06 } : undefined,
        data: cmp.lines[r.id] ?? [], sampling: state ? undefined : "lttb", animation: false,
      });
    });
  const ta = axisDepth(depth, line, resolve("var(--edge-2)"));
  const axis = (s: number) => ({
      // Bars start at zero (otherwise the height misleads, also between current and comparison bar); lines scale to their values
      type: "value" as const, position: s === 0 ? ("left" as const) : ("right" as const), scale: !barSeriesOptions.some((b) => b.yAxisIndex === s), name: unitsPage[s].join(", "),
      nameTextStyle: { color: text2, fontSize: 12, align: s === 0 ? ("left" as const) : ("right" as const) },
      axisLabel: { color: text2, fontSize: 12, formatter: (v: number) => number(v, Math.abs(v) < 10 && v % 1 ? 1 : 0) },
      splitLine: { show: s === 0, lineStyle: { color: line } }, axisLine: { show: false }, axisTick: { show: false }, ...ta.y,
    });
    const right = pages.includes(1);
    const all = [...barSeriesOptions, ...series];
    const area = zoom ?? null;
    c.setOption({
      animation: false, backgroundColor: "transparent", textStyle: { fontFamily: "inherit" },
      grid: { left: 8, right: (right ? 8 : 16) + ta.right, top: 28, bottom: 52, containLabel: true },
      xAxis: { type: "time", min: xMin, max: xMax, axisLabel: { color: text2, fontSize: 12, hideOverlap: true, formatter: (v: number) => axisTime(v, span) }, axisLine: { lineStyle: { color: line } }, axisTick: { show: false }, splitLine: { show: false }, ...ta.x },
      yAxis: right ? [axis(0), axis(1)] : [axis(0)],
      series: all,
      brush: { xAxisIndex: 0, brushLink: "none", throttleType: "debounce", throttleDelay: 100, brushStyle: { borderWidth: 1, color: resolve("var(--accent-soft)"), borderColor: resolve("var(--accent)") } },
      dataZoom: [
        { type: "inside", xAxisIndex: 0, zoomOnMouseWheel: true, moveOnMouseMove: false, filterMode: "none", ...(area ? { startValue: area[0], endValue: area[1] } : { start: 0, end: 100 }) },
        { type: "slider", xAxisIndex: 0, height: 18, bottom: 6, filterMode: "none", borderColor: line, backgroundColor: "transparent", fillerColor: resolve("var(--accent-soft)"), handleStyle: { color: resolve("var(--accent)"), borderColor: resolve("var(--accent)") }, moveHandleStyle: { color: resolve("var(--accent)") }, dataBackground: { lineStyle: { color: line }, areaStyle: { color: line } }, selectedDataBackground: { lineStyle: { color: resolve("var(--accent)") }, areaStyle: { color: resolve("var(--accent-soft)") } }, textStyle: { color: text2, fontSize: 12 }, labelFormatter: (v: number) => (span > 2 * DAY ? date(v) : timeFmt(v)), ...(area ? { startValue: area[0], endValue: area[1] } : { start: 0, end: 100 }) },
      ],
      tooltip: {
        trigger: "axis", confine: true, backgroundColor: resolve("var(--surface-overlay)"), borderColor: line, textStyle: { color: text1, fontSize: 13 },
        formatter: (ps: unknown) => {
          const t0 = (ps as { axisValue?: number }[])[0]?.axisValue;
          if (t0 == null) return "";
          const withBars = tip.some((x) => x.ba);
          // Header by resolution: day (date), hour (date and hour span), raw value (date and time); bars: section in the grid
          const header = withBars ? `${intervalText(intervalStart(t0, interval), interval)} · ${T.bar.je[interval]}` : comparisonTimeText(t0, level);
          const lineTolerance = level === "day" ? 0.75 * DAY : level === "hour" ? 2700e3 : Math.max(span / 120, 120e3);
          const small = (content: string, extra = "") => `<div style="font-size:11px;opacity:.75;margin:0 0 2px 18px${extra}">${content}</div>`;
          const row = (badge: string, name: string, value: string, muted = false) =>
            `<div style="display:flex;justify-content:space-between;gap:16px${muted ? ";opacity:.85" : ""}"><span>${badge}${esc(name)}</span><b style="font-variant-numeric:tabular-nums">${esc(value)}</b></div>`;
          const table_rows: string[] = [];
          for (const x of tip) {
            const { r, ba } = x, e = r.unit ? " " + r.unit : "", tol = ba ? INTERVAL_HALF[interval] : lineTolerance;
            const a = following(x.current, t0, tol), g = withComparison ? following(x.vg, t0, tol) : undefined;
            if (!a && !g) continue;
            const text = (v: number | null | undefined, eb: Level) => (v == null ? "–"
              : ba === "cost" ? `${r.direction === "generation" ? T.bar.earnings : T.bar.cost} ${euro(v)}`
              : ba ? `${r.kind === "counter" ? T.bar.consumption : T.bar.mean} ${valueText(r, ba, v, eb)}` : valueText(r, ba, v, eb));
            if (a) {
              table_rows.push(row(`<span style="display:inline-block;width:10px;height:10px;margin:0 6px 0 0;border-radius:50%;background:${x.color}"></span>`, x.name, text(a[1], level)));
              const b = ba ? undefined : bandJe.get(x.id)?.get(a[0]);
              if (b) table_rows.push(small(`${T.chart.min} ${esc(number(b[0], 1) + e)} · ${T.chart.max} ${esc(number(b[1], 1) + e)}`));
              table_rows.push(small(esc(topicPath(r)), ";opacity:.65;margin-bottom:4px;max-width:280px;overflow-wrap:anywhere"));
            }
            if (g) {
              // Comparison: dashed marker, real time (section for bars) and difference current minus comparison
              table_rows.push(row(`<span style="display:inline-block;width:12px;margin:0 4px 0 0;border-top:2px dashed ${x.color};vertical-align:middle"></span>`, `${x.name} ${vName}`, text(g[1], ba ? level : vLevel), true));
              const d = a ? differenceText(r, ba, a[1], g[1]) : "";
              table_rows.push(small(esc(ba ? intervalText(g[2], interval) : comparisonTimeText(g[2], vLevel)) + (d ? ` · ${esc(T.comparison.difference)} <b style="font-variant-numeric:tabular-nums">${esc(d)}</b>` : ""), ";margin-bottom:4px"));
            }
          }
          if (!table_rows.length) return "";
          return `<div>${esc(header)}</div>${table_rows.join("")}`;
        },
      },
    }, { notMerge: true });
    c.dispatchAction({ type: "takeGlobalCursor", key: "brush", brushOption: { brushType: "lineX", brushMode: "single" } });
  }, [tile, seriesList, pages, start, left, end, axisEnd, span, zoom, data, cmp, vLevel, bands, level, timeWindow, withComparison, theme, bar, interval, xMin, xMax, language, depth]);

  // Legend of the comparison: per series the comparison value at the last current value (real time) and the difference
  const vName = T.comparison.names[timeWindow.comparison];
  const entries = !withComparison ? [] : tile.seriesList.flatMap((kr) => {
    const r = seriesList.find((x) => x.id === kr.seriesId); if (!r) return [];
    const appearance = kr.kind ?? "line", ba = appearance === "line" ? undefined : appearance, color = lineColor(kr.color, r.color);
    let current: number | null = null, ref: ComparisonPoints[number] | undefined, first: number | undefined;
    if (appearance === "line") {
      const p = data[r.id] ?? [], vp = cmp.lines[r.id] ?? [], tRef = p.length ? p[p.length - 1][0] : end;
      current = p.length ? p[p.length - 1][1] : null;
      for (let i = vp.length - 1; i >= 0; i--) if (vp[i][0] <= tRef) { ref = vp[i]; break; }
      first = vp[0]?.[2];
    } else {
      const z = (bar[r.id] ?? []).filter((x) => barValue(appearance, r)(x) != null).pop(), vp = cmp.barPrev[r.id] ?? [];
      if (z) { current = barValue(appearance, r)(z); ref = vp.find((x) => x[0] === intervalMiddle(z[0], interval)); }
      else ref = vp[vp.length - 1];
      first = vp.find((x) => x[1] != null)?.[2];
    }
    const timeText = (t: number) => (ba ? intervalText(t, interval) : comparisonTimeText(t, vLevel));
    // Comparison values start well after the start of the comparison range: recording younger or a gap
    const late = first != null && first > timeWindow.gStart + Math.max((timeWindow.gEnd - timeWindow.gStart) * 0.05, 3600e3) ? timeText(first) : "";
    return [{ id: r.id, name: displayName(r), color, empty: first == null, value: ref ? valueText(r, ba, ref[1], ba ? level : vLevel) : "", time: ref ? timeText(ref[2]) : "",
      diff: ref ? differenceText(r, ba, current, ref[1]) : "", late }];
  });
  const allEmpty = entries.length > 0 && entries.every((x) => x.empty);

  const description = T.chart.description(tile.title, tile.seriesList.length, axisAttr.split(",").map((a) => T.chart.axes[a] ?? a).join(", "));
  return (
    <>
    <div ref={root} className="chart" role="img" aria-label={description} data-axes={axisAttr} data-seriesList={tile.seriesList.length}
      data-comparison={withComparison ? "yes" : "no"} data-comparison-kind={withComparison ? timeWindow.comparison : ""} data-left={left} data-axes-end={axisEnd} data-tag={timeWindow.day ? "yes" : "no"}
      data-level={level} data-band={bandCount} data-running={timeWindow.running ? "yes" : "no"} data-zoom={zoom ? `${zoom[0]}-${zoom[1]}` : ""}
      data-bar={barSeries.length} data-interval={barSeries.length ? interval : ""} data-bar-number={barFirst.filter((z) => z[1] != null || z[3] != null).length}
      data-bar-comparison={barCmp.length} data-bar-kind={barSeries.map((kr) => kr.kind).join(",")}
      data-comparison-points={comparisonPoints} data-comparison-raised={timeWindow.raised ? "yes" : "no"} data-comparison-level={withComparison ? vLevel : ""} />
    {withComparison && (
      <div className="comparison-legend" data-comparison-empty={comparisonLoaded && allEmpty ? "yes" : "no"} aria-label={T.comparison.legendLong}>
        <p className="comparison-header">
          <span className="comparison-dash" aria-hidden="true" />
          <span>{T.comparison.legend(vName, comparisonRangeText(timeWindow))}</span>
          {timeWindow.raised && timeWindow.comparisonChosen && <span className="comparison-extras" data-raised="yes">{T.comparison.raised(T.comparison.names[timeWindow.comparisonChosen], vName)}</span>}
          {vLevel !== level && <span className="comparison-extras" data-comparison-level={vLevel}>{T.comparison.fromMetrics(T.range.resolution[vLevel])}</span>}
        </p>
        {comparisonLoaded && allEmpty
          ? <p className="comparison-empty" role="status">{T.comparison.noData(vName, comparisonRangeText(timeWindow))}</p>
          : <ul className="comparison-entries">
              {entries.map((x) => (
                <li key={x.id} className="comparison-entry" data-series={x.id} data-empty={x.empty ? "yes" : "no"}>
                  <span className="comparison-dash" style={{ borderColor: x.color }} aria-hidden="true" />
                  <span className="comparison-name">{x.name}</span>
                  {x.empty ? <span className="comparison-extras">{comparisonLoaded ? T.comparison.noValue : T.load}</span>
                    : <span>{x.time && `${x.time}: `}<b>{x.value || "–"}</b>{x.diff && <> · {T.comparison.difference} <b data-difference={x.diff}>{x.diff}</b></>}</span>}
                  {x.late && <span className="comparison-extras">{T.comparison.firstFrom(x.late)}</span>}
                </li>
              ))}
            </ul>}
      </div>
    )}
    </>
  );
}
