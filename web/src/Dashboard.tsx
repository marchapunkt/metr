import { useEffect, useState, type DragEvent } from "react";
import { Activity, ChevronLeft, ChevronRight, Euro, GripVertical, MoreHorizontal, Plus, ListTree, RotateCcw } from "lucide-react";
import { useAppearance } from "./appearance";
import { useStore, useTree } from "./store";
import { RANGES } from "./range";
import { fromDate, browse, dateText, windowFor, CALENDAR, matchingComparisons, matchingComparison, INTERVAL, intervalFor, COMPARISONS, shift, type Level, type TimeWindow, type Interval, type Comparison, type Choice } from "./window";
import { useMenu, type MenuEntry } from "./menu";
import { Chart, unitIn } from "./Chart";
import { splitValue } from "./depth";
import { Dialog, Empty, Spark, Status } from "./ui";
import { TopicTree } from "./TopicTree";
import { PALETTE, lineColor } from "./color";
import { ColorDialog } from "./ColorDialog";
import { AliasDialog } from "./AliasDialog";
import { displayName, withoutAlias, topicPath } from "./alias";
import { T } from "./i18n";
import { agentName, csvAddress, euro, get, loadCostMetrics, loadOverview, loadConsumption, type CostPeriod, type ConsumptionSeries } from "./api";
import { useBar, useSeriesValues } from "./values";
import { date, dateTime, year, monthYear, weekdayDate, number, time, timezoneName } from "./time";
import { walk } from "./router";
import type { Dashboard, Appearance, Tile, TileComparison, Series, Overview } from "./types";

/** The export comes from the server (timestamps in the installation time zone); the browser downloads it as a file. */
function csvExport(k: Tile, present: Series[], start: number, end: number, level: Level) {
  const ids = k.seriesList.map((x) => x.seriesId).filter((id) => present.some((r) => r.id === id));
  if (ids.length === 0) return;
  const a = document.createElement("a"); a.href = csvAddress(ids, start, end, k.title, level); a.download = "";
  document.body.appendChild(a); a.click(); a.remove();
}

function NameDialog({ title, start, ok, close }: { title: string; start: string; ok: (n: string) => void; close: () => void }) {
  const [n, setN] = useState(start);
  return (
    <Dialog title={title} open close={close} actions={<><button className="button" onClick={close}>{T.cancel}</button><button className="button button-primary" disabled={!n.trim()} onClick={() => { ok(n.trim()); close(); }}>{T.a.apply}</button></>}>
      <label className="field"><span>{T.a.name}</span><input autoFocus value={n} maxLength={60} onChange={(e) => setN(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && n.trim()) { ok(n.trim()); close(); } }} /></label>
    </Dialog>
  );
}

/** Metrics of a dashboard: selected series in display order, without a choice the first four series (only existing, not ended). */
export const effectiveMetrics = (d: Dashboard, seriesList: Series[]): string[] => {
  const ok = seriesList.filter((r) => !r.ended).map((r) => r.id);
  return d.metrics ? d.metrics.filter((id) => ok.includes(id)) : ok.slice(0, 4);
};
interface MetricApi { series_id: number; time: string | null; value: number | null; yesterday: number | null; yesterday_time: string | null; comparison?: string; reference?: number | null; reference_time?: string | null; since: string | null; anomalous: boolean; z: number | null; base: string }
/** Effective comparison of a tile: null = none, true = as chosen in the dashboard, otherwise fixed. */
export const tileComparison = (v: TileComparison, dashboard: Comparison): Comparison | null => (v === false ? null : v === true ? dashboard : v);

/** Metric tiles (style tiles) or large, thin numbers (style open): value, comparison at the same time of day in the chosen comparison
 *  (yesterday, a week ago, a month ago, a year ago), notable deviation in the accent;
 *  states without difference, instead "since hh:mm". Order by dragging, stored in the dashboard (server). */
function Metrics({ dashboard, rest }: { dashboard: Dashboard; rest: Series[] }) {
  const { s, set } = useStore();
  const ids = effectiveMetrics(dashboard, rest), key = ids.join(","), vg = s.comparison;
  const [values, setValues] = useState<Record<string, MetricApi>>({});
  useEffect(() => {
    if (!key) return;
    let aus = false;
    const load = () => get<MetricApi[]>(`/api/metrics?seriesList=${key}&comparison=${vg}`).then((l) => { if (!aus) setValues(Object.fromEntries(l.map((x) => [String(x.series_id), x]))); }).catch(() => { /* old values stay */ });
    void load(); const t = window.setInterval(() => void load(), 60_000);
    return () => { aus = true; window.clearInterval(t); };
  }, [key, vg]);
  const shift = (start: string, to: string) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== dashboard.id) return d;
    const l = effectiveMetrics(d, rest).filter((x) => x !== start), i = l.indexOf(to);
    l.splice(i < 0 ? l.length : i, 0, start);
    return { ...d, metrics: l };
  }) }));
  if (!ids.length) return null;
  return (
    <div className="metrics" aria-label={T.dash.metrics}>
      {ids.map((id) => {
        const r = rest.find((x) => x.id === id)!, w = values[id], e = r.unit ? " " + r.unit : "";
        const n = s.last[id]?.value ?? w?.value ?? null, state = r.type === "state";
        const text = (x: number | null | undefined) => (x == null ? "–" : state ? (x >= 0.5 ? T.a.on : T.a.off) : number(x, 1) + e);
        // Comparison value of the chosen comparison (older servers without "reference": yesterday)
        const ref = w ? (w.comparison === vg ? w.reference ?? null : vg === "previous_day" ? w.yesterday : null) : null;
        const diff = !state && n != null && ref != null ? n - ref : null;
        const diffText = diff == null ? null : `${diff >= 0 ? "+" : "−"}${number(Math.abs(diff), 1)}${e}`;
        const meta = state ? (w?.since ? T.dash.since(time(Date.parse(w.since))) : "") : ref != null ? `${T.comparison.metric[vg]} ${text(ref)}` : T.comparison.metricNone[vg];
        return (
          <div key={id} className="metric" data-series={id} data-comparison={vg} data-anomalous={w?.anomalous ? "yes" : "no"} data-state={state ? "yes" : "no"} draggable
            onDragStart={(ev) => { ev.dataTransfer.setData("application/x-metric", id); ev.dataTransfer.effectAllowed = "move"; }}
            onDragOver={(ev) => { if (ev.dataTransfer.types.includes("application/x-metric")) ev.preventDefault(); }}
            onDrop={(ev) => { const start = ev.dataTransfer.getData("application/x-metric"); if (start && start !== id) { ev.preventDefault(); shift(start, id); } }}
            title={w?.anomalous ? T.dash.anomalous(w.base) : undefined}>
            <span className="metric-icon" aria-hidden="true"><Activity size={18} /></span>
            <span className="metric-label" title={topicPath(r)}>{displayName(r)}</span>
            <span className="metric-value number"><Value t={text(n)} /></span>
            <span className="metric-meta">{diffText && <span className="metric-diff" data-anomalous={w?.anomalous ? "yes" : "no"}>{diffText}</span>}<span>{meta}</span></span>
          </div>
        );
      })}
    </div>
  );
}

/** Metric: number and unit separated (unit small beside it in the finish measuring instrument); otherwise the value looks the same. */
const Value = ({ t }: { t: string }) => { const [z, e] = splitValue(t); return <>{z}{e && <span className="metric-unit">{e}</span>}</>; };

/** Price set up: counter with fixed price or price series (only then are there costs). */
export const hasPrice = (r: Series | undefined) => !!r && r.kind === "counter" && ((r.priceKind === "fixed" && r.priceFixed != null) || (r.priceKind === "series" && r.priceSeries != null));
/** Whole range of the choice (calendar period in full, free until the end of the to-day), for the automatic grid of the bars. */
const periodSpan = (f: TimeWindow, w: Choice) => (f.calendar ? shift(f.start, f.calendar, 1) : w.range === "free" && Number.isFinite(fromDate(w.end)) ? shift(fromDate(w.end), "day", 1) : f.axisEnd) - f.start;

/** Costs as metrics: today, this week, this month, this year (net = cost minus revenue), each against the same section of the
 *  chosen comparison up to the same time of day. Only if at least one counter has a price. */
function CostMetrics() {
  const { s } = useStore();
  const { style } = useAppearance();
  const vg = s.comparison, prices = s.seriesList.filter(hasPrice).map((r) => `${r.id}:${r.priceKind}:${r.priceFixed}:${r.priceSeries}:${r.direction}:${r.priceUnit}`).join(",");
  const [d, setD] = useState<CostPeriod[] | null>(null);
  useEffect(() => {
    if (!prices) { setD(null); return; }
    let aus = false;
    const load = () => loadCostMetrics(vg).then((x) => { if (!aus) setD(x.seriesList.length ? x.periods : null); }).catch(() => { /* old values stay */ });
    void load(); const t = window.setInterval(() => void load(), 60_000);
    return () => { aus = true; window.clearInterval(t); };
  }, [vg, prices]);
  if (!d) return null;
  return (
    <section className={"metrics cost-metrics" + (style === "glass" ? " panel" : "")} aria-label={T.cost.title}>
      {d.map((p) => {
        const withEarnings = p.earnings > 0 || p.comparison.earnings > 0, diff = p.difference_net;
        const back = T.cost.back[p.comparison.back] ?? p.comparison.back;
        return (
          <div key={p.period} className="metric cost-metric" data-period={p.period} data-net={p.net} data-comparison-net={p.comparison.net} data-back={p.comparison.back}
            title={T.dash.costTitle(T.cost.periods[p.period], euro(p.cost), withEarnings ? euro(p.earnings) : "", `${back} ${T.cost.untilNow}`, euro(p.comparison.net))}>
            <span className="metric-icon" aria-hidden="true"><Euro size={18} /></span>
            <span className="metric-label">{T.cost.label[p.period]}{withEarnings ? ` (${T.cost.net})` : ""}</span>
            <span className="metric-value number"><Value t={euro(p.net)} /></span>
            <span className="metric-meta">
              <span className="metric-diff" data-anomalous="no">{diff >= 0 ? "+" : "−"}{euro(Math.abs(diff))}</span>
              <span>{back} {euro(p.comparison.net)}{withEarnings ? T.dash.withEarnings(euro(p.earnings)) : ""}</span>
            </span>
          </div>
        );
      })}
    </section>
  );
}

function TileView({ k, index, count, shift }: { k: Tile; index: number; count: number; shift: (start: string, to: string) => void }) {
  const { s, now, changeTile, set, record, report, setAlias, setColor } = useStore();
  const menu = useMenu();
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const [rename, setRename] = useState(false);
  const [aliasId, setAliasId] = useState<string | null>(null);
  const [colorId, setColorId] = useState<string | null>(null);
  const [draggingOver, setDraggingOver] = useState(false);
  const end = Math.floor(now / 1000) * 1000;
  const choice = useChoice(), kind = tileComparison(k.comparison, s.comparison);
  const timeWindow = windowFor(choice, end, kind);
  const da = (id: string) => !s.loaded || s.seriesList.some((r) => r.id === id);
  // Lines load raw values or metrics, bars consumption/cost/mean per grid section (grid selectable, otherwise by range)
  const lineIds = k.seriesList.filter((x) => (x.kind ?? "line") === "line").map((x) => x.seriesId).filter(da);
  const barIds = k.seriesList.filter((x) => (x.kind ?? "line") !== "line").map((x) => x.seriesId).filter(da);
  const intervalAuto = intervalFor(periodSpan(timeWindow, choice));
  const interval: Interval = k.interval && k.interval !== "auto" ? k.interval : intervalAuto;
  const { data, bands, comparison: comparisonData, level, comparisonLevel, loaded: valuesLoaded, error } = useSeriesValues(lineIds, s.seriesList.filter((r) => r.type === "state").map((r) => r.id), end, choice, kind);
  const bar = useBar(barIds, end, choice, kind, interval);

  const remove = () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.activeDashboard ? { ...d, tiles: d.tiles.filter((x) => x.id !== k.id) } : d)) }));
  const move = (delta: number) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== z.activeDashboard) return d;
    const a = [...d.tiles], i = a.findIndex((x) => x.id === k.id), j = i + delta;
    if (j < 0 || j >= a.length) return d;
    [a[i], a[j]] = [a[j], a[i]]; return { ...d, tiles: a };
  }) }));
  const add = (seriesId: string) => {
    if (k.seriesList.some((x) => x.seriesId === seriesId)) { report(T.dash.seriesAlreadyThere); return; }
    // Counters come as "consumption" bars (recommended); the appearance can be changed per series
    const counter = s.seriesList.find((r) => r.id === seriesId)?.kind === "counter";
    changeTile(k.id, (x) => ({ ...x, seriesList: [...x.seriesList, { seriesId, color: PALETTE[x.seriesList.length % PALETTE.length], axis: "auto", smooth: false, ...(counter ? { kind: "consumption" as const } : {}) }] }));
    report(counter ? T.dash.counterAdded : T.dash.seriesAdd);
  };

  /** Switch on the chart: comparison on (last chosen kind, otherwise as in the dashboard) or off (the kind stays remembered). Stored in the dashboard. */
  const toggleComparison = () => changeTile(k.id, (x) => (x.comparison === false
    ? { ...x, comparison: x.comparisonLast ?? true }
    : { ...x, comparison: false, comparisonLast: x.comparison }));
  const tileMenu = (): MenuEntry[] => [
    // Comparison: off, as chosen in the dashboard, or fixed for this tile; only comparisons that fit the time range (window.ts, matchingComparisons)
    { label: T.comparison.none, checkbox: k.comparison === false, onClick: () => changeTile(k.id, (x) => ({ ...x, comparison: false, ...(x.comparison !== false ? { comparisonLast: x.comparison } : {}) })) },
    { label: T.comparison.likeDashboard(T.comparison.names[matchingComparison(choice, s.comparison)]), checkbox: k.comparison === true, onClick: () => changeTile(k.id, (x) => ({ ...x, comparison: true })) },
    ...matchingComparisons(choice).map((v): MenuEntry => ({ label: T.comparison.fixed(T.comparison.names[v]), checkbox: k.comparison === v, onClick: () => changeTile(k.id, (x) => ({ ...x, comparison: v })) })),
    { kind: "separator" },
    // Appearance of all series: line or bar (counter: consumption, otherwise mean) or cost bars (only counters with a price)
    ...(["line", "consumption", "cost"] as Appearance[]).filter((d) => d !== "cost" || k.seriesList.some((x) => hasPrice(s.seriesList.find((r) => r.id === x.seriesId)))).map((d): MenuEntry => ({
      label: T.bar.all[d], checkbox: k.seriesList.length > 0 && k.seriesList.every((x) => (x.kind ?? "line") === (d === "cost" && !hasPrice(s.seriesList.find((r) => r.id === x.seriesId)) ? "consumption" : d)),
      onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((r) => ({ ...r, kind: d === "cost" && !hasPrice(s.seriesList.find((y) => y.id === r.seriesId)) ? "consumption" : d })) })),
    })),
    { kind: "separator" },
    { label: T.dash.smoothingAll, checkbox: k.seriesList.length > 0 && k.seriesList.every((r) => r.smooth), onClick: () => changeTile(k.id, (x) => { const an = !x.seriesList.every((r) => r.smooth); return { ...x, seriesList: x.seriesList.map((r) => ({ ...r, smooth: an })) }; }) },
    { label: k.wide ? T.dash.narrow : T.dash.wide, onClick: () => changeTile(k.id, (x) => ({ ...x, wide: !x.wide })) },
    { kind: "separator" },
    { label: T.dash.csv, onClick: () => csvExport(k, s.seriesList, timeWindow.start, timeWindow.end, level) },
    { label: T.a.rename, onClick: () => setRename(true) },
    { label: T.dash.toFront, onClick: () => move(-1) },
    { label: T.dash.toBack, onClick: () => move(1) },
    { kind: "separator" },
    { label: T.dash.removeChart, danger: true, onClick: remove },
  ];
  /** Legend menu: show the series as a metric at the top of the dashboard or stop showing it (stored in the dashboard). */
  const metricEntry = (seriesId: string): MenuEntry => {
    const dash = s.dashboards.find((x) => x.id === s.activeDashboard);
    const isSet = !!dash && effectiveMetrics(dash, s.seriesList).includes(seriesId);
    return { label: isSet ? T.dash.noMetric : T.dash.asMetric, onClick: () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
      if (d.id !== z.activeDashboard) return d;
      const previous = effectiveMetrics(d, z.seriesList);
      return { ...d, metrics: isSet ? previous.filter((x) => x !== seriesId) : [...previous, seriesId].slice(0, 8) };
    }) })) };
  };
  const chipMenu = (seriesId: string): MenuEntry[] => {
    const kr = k.seriesList.find((x) => x.seriesId === seriesId)!, r = s.seriesList.find((x) => x.id === seriesId), appearance = kr.kind ?? "line";
    const set = (d: Appearance) => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((y) => (y.seriesId === seriesId ? { ...y, kind: d } : y)) }));
    return [
      { label: T.bar.appearance.line, checkbox: appearance === "line", onClick: () => set("line") },
      { label: (r?.kind === "counter" ? T.bar.appearance.consumption : T.dash.barMean) + (r?.kind === "counter" ? T.bar.recommended : ""), checkbox: appearance === "consumption", onClick: () => set("consumption") },
      ...(hasPrice(r) ? [{ label: (r?.direction === "generation" ? T.dash.barEarnings : T.bar.appearance.cost), checkbox: appearance === "cost", onClick: () => set("cost") }] : []),
      { kind: "separator" },
      { label: T.aliasChange, onClick: () => setAliasId(seriesId) },
      { label: T.changeColor, onClick: () => setColorId(seriesId) },
      { kind: "separator" },
      { label: T.dash.axisLeft, checkbox: kr.axis === "left", onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((r) => (r.seriesId === seriesId ? { ...r, axis: "left" } : r)) })) },
      { label: T.dash.axisRight, checkbox: kr.axis === "right", onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((r) => (r.seriesId === seriesId ? { ...r, axis: "right" } : r)) })) },
      { label: T.dash.axisAuto, checkbox: kr.axis === "auto", onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((r) => (r.seriesId === seriesId ? { ...r, axis: "auto" } : r)) })) },
      { label: T.dash.smoothing, checkbox: kr.smooth, onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.map((r) => (r.seriesId === seriesId ? { ...r, smooth: !r.smooth } : r)) })) },
      { kind: "separator" },
      metricEntry(seriesId),
      { kind: "separator" },
      { label: T.dash.fromChart, danger: true, onClick: () => changeTile(k.id, (x) => ({ ...x, seriesList: x.seriesList.filter((r) => r.seriesId !== seriesId) })) },
    ];
  };

  /** Dragged from the tree: insert an existing series, otherwise start recording and insert the new series. */
  const onDrop = async (e: DragEvent) => {
    e.preventDefault(); setDraggingOver(false);
    const kid = e.dataTransfer.getData("application/x-tile");
    if (kid) { if (kid !== k.id) shift(kid, k.id); return; }
    const raw = e.dataTransfer.getData("application/x-series");
    if (!raw) return;
    const { topic, field, broker } = JSON.parse(raw) as { topic: string; field?: string; broker: string };
    let r = s.seriesList.find((x) => x.broker === broker && x.topic === topic && x.field === field && !x.ended);
    if (!r) { r = (await record(topic, field, broker)) ?? undefined; if (!r) return; }
    add(r.id);
  };
  const available = s.seriesList.filter((r) => !k.seriesList.some((x) => x.seriesId === r.id));

  return (
    <article className="tile panel" data-tile-id={k.id} data-wide={k.wide ? "yes" : "no"} data-over={draggingOver ? "yes" : "no"} aria-label={k.title}
      onDragOver={(e) => { e.preventDefault(); setDraggingOver(true); }} onDragLeave={() => setDraggingOver(false)} onDrop={onDrop}
      onContextMenu={(e) => { if ((e.target as HTMLElement).closest(".chip")) return; menu.show(e, T.dash.chart(k.title), tileMenu()); }}>
      <header className="tile-header">
        <button type="button" className="button button-icon griff" draggable aria-label={T.dash.shift(k.title)} title={T.dash.drag}
          onDragStart={(e) => { e.dataTransfer.setData("application/x-tile", k.id); e.dataTransfer.effectAllowed = "move"; }}><GripVertical size={16} aria-hidden="true" /></button>
        <h3 className="tile-title" title={k.title}>{k.title}</h3>
        {kind && <span className="badge badge-info" data-comparison-kind={timeWindow.comparison}
          title={timeWindow.raised ? T.comparison.raised(T.comparison.names[kind], T.comparison.names[timeWindow.comparison]) : undefined}>{T.comparison.badge(T.comparison.names[timeWindow.comparison])}</span>}
        {agentName(k.createdBy) && <span className="badge badge-info" data-agent={agentName(k.createdBy)!} title={k.purpose ? T.a.purpose(k.purpose) : undefined}>{T.a.fromAgent}</span>}
        {k.seriesList.length > 0 && (
          <label className="toggle-row tile-comparison" title={T.comparison.toggleLong(k.title)}>
            <button type="button" role="switch" aria-checked={kind !== null} aria-label={T.comparison.toggleLong(k.title)} className="toggle" data-comparison-toggle={k.id} onClick={toggleComparison}><span className="toggle-button" /></button>
            <span className="tile-comparison-text">{T.comparison.toggle}</span>
          </label>
        )}
        <button type="button" className="button button-icon" aria-label={T.dash.menuChart(k.title)} onClick={(e) => menu.showAt(e.currentTarget, T.dash.chart(k.title), tileMenu())}><MoreHorizontal size={16} aria-hidden="true" /></button>
      </header>
      {agentName(k.createdBy) && k.purpose && <p className="small agent-purpose">{T.a.agentPurpose(agentName(k.createdBy)!, k.purpose)}</p>}
      {k.seriesList.length === 0
        ? <Empty title={T.dash.noSeries} text={T.dash.noSeriesText} />
        : <Chart tile={k} seriesList={s.seriesList} now={now} timeWindow={timeWindow} data={data} comparisonData={comparisonData} bands={bands} level={level} zoom={zoom} onZoom={setZoom}
            bar={bar.data} barComparison={bar.comparison} interval={interval} comparisonLevel={comparisonLevel}
            comparisonLoaded={(lineIds.length === 0 || valuesLoaded) && (barIds.length === 0 || bar.loaded)} />}
      {(error || bar.error) && <p className="error-text" role="alert">{error || bar.error}</p>}
      <footer className="tile-footer">
        <ul className="chips" aria-label={T.dash.seriesIn}>
          {k.seriesList.map((kr) => {
            const r = s.seriesList.find((x) => x.id === kr.seriesId); if (!r) return null;
            return (
              <li key={kr.seriesId}>
                <button type="button" className="chip" data-series={r.id} title={topicPath(r)} onClick={(e) => menu.showAt(e.currentTarget, T.dash.series(r.name), chipMenu(kr.seriesId))}
                  onContextMenu={(e) => menu.show(e, T.dash.series(r.name), chipMenu(kr.seriesId))}>
                  <span className="chip-color" style={{ background: lineColor(kr.color, r.color) }} data-color={lineColor(kr.color, r.color)} aria-hidden="true" />
                  <span>{displayName(r)}{unitIn(kr, r) ? ` (${unitIn(kr, r)})` : ""}{(kr.kind ?? "line") !== "line" && <span className="chip-kind" data-kind={kr.kind}> · {kr.kind === "cost" ? (r.direction === "generation" ? T.bar.earnings : T.bar.cost) : r.kind === "counter" ? T.bar.consumption : T.bar.mean}</span>}</span>
                </button>
              </li>
            );
          })}
        </ul>
        <div className="tile-tool">
          {lineIds.length > 0 && level !== "raw" && <span className="small tile-level" data-level={level} title={T.range.band}>{T.range.resolution[level]}</span>}
          {barIds.length > 0 && (
            <select className="selection selection-interval" aria-label={`${T.bar.interval} ${k.title}`} title={T.bar.interval} value={k.interval ?? "auto"} onChange={(e) => changeTile(k.id, (x) => ({ ...x, interval: e.target.value as Interval | "auto" }))}>
              <option value="auto">{T.bar.intervalAuto(T.bar.je[intervalAuto])}</option>
              {INTERVAL.map((r) => <option key={r} value={r}>{T.bar.je[r]}</option>)}
            </select>
          )}
          {zoom && <button type="button" className="button" onClick={() => setZoom(null)}><RotateCcw size={14} aria-hidden="true" /> {T.dash.zoom(zoom[1] - zoom[0] > 86400e3 ? T.a.startEnd(dateTime(zoom[0]), dateTime(zoom[1])) : T.a.startEnd(time(zoom[0]), time(zoom[1])))}</button>}
          {available.length > 0 && (
            <select className="selection" aria-label={T.dash.seriesTo(k.title)} value="" onChange={(e) => { if (e.target.value) add(e.target.value); }}>
              <option value="">{T.dash.addSeries}</option>
              {available.map((r) => <option key={r.id} value={r.id}>{displayName(r)}</option>)}
            </select>
          )}
        </div>
      </footer>
      {colorId && (() => { const r = s.seriesList.find((x) => x.id === colorId); return r ? <ColorDialog current={r.color} name={displayName(r)} ok={(f) => void setColor(r.id, f)} close={() => setColorId(null)} /> : null; })()}
      {aliasId && (() => { const r = s.seriesList.find((x) => x.id === aliasId); return r ? <AliasDialog start={withoutAlias(r) ? "" : r.name} topic={topicPath(r)} ok={(a) => void setAlias(r.id, a)} close={() => setAliasId(null)} /> : null; })()}
      {rename && <NameDialog title={T.dash.renameTitle} start={k.title} ok={(n) => changeTile(k.id, (x) => ({ ...x, title: n }))} close={() => setRename(false)} />}
      <span className="sr-only" aria-live="polite">{T.dash.position(index + 1, count)}</span>
    </article>
  );
}

/** Selected range from the store (calendar range with date of the shown period, free with from and to). */
export function useChoice(): Choice {
  const { s } = useStore();
  return s.range === "free" ? { range: "free", start: s.rangeStart, end: s.rangeEnd } : CALENDAR[s.range] ? { range: s.range, start: s.rangeStart } : { range: s.range };
}
/** Label of the shown period (e.g. December 2026, week 49 2026, 01.11.2026 to 30.11.2026). */
function periodText(f: TimeWindow, range: string): string {
  const k = f.calendar, endAt = k ? shift(f.start, k, 1) - 1 : f.end - 1;
  if (k === "year") return year(f.start);
  if (k === "month") return monthYear(f.start);
  if (k === "day") return weekdayDate(f.start);
  if (k === "week") {
    // ISO calendar week: the week with the Thursday; year of the Thursday
    const d = new Date(fromDate(dateText(shift(f.start, "day", 3))) + 12 * 3600e3), jan4 = Date.UTC(d.getUTCFullYear(), 0, 4);
    const wo1 = jan4 - ((new Date(jan4).getUTCDay() + 6) % 7) * 86400e3;
    const kw = Math.floor((Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()) - wo1) / (7 * 86400e3)) + 1;
    return T.dash.kw(T.range.kw(kw, d.getUTCFullYear()), date(f.start), date(endAt));
  }
  if (range === "free") return T.a.startEnd(date(f.start), date(endAt));
  return T.range.rolling[range] ?? "";
}
/** Row below the toolbar: period with arrows (calendar ranges) or date picker (free), comparison, resolution. */
function Timeline({ now }: { now: number }) {
  const { s, set } = useStore();
  const choice = useChoice(), f = windowFor(choice, now), cal = f.calendar;
  const back = cal ? browse(choice, now, -1) : null, prev = cal ? browse(choice, now, 1) : null;
  const today = dateText(now);
  const freeOk = s.range !== "free" || (Number.isFinite(fromDate(s.rangeStart)) && Number.isFinite(fromDate(s.rangeEnd)) && s.rangeStart <= s.rangeEnd && s.rangeEnd <= today);
  return (
    <div className="timeline" data-range={s.range}>
      <div className="timeline-period">
        {cal && <button type="button" className="button button-icon" aria-label={T.range.back[cal]} title={T.range.back[cal]} disabled={back === null} onClick={() => back !== null && set((x) => ({ ...x, rangeStart: back }))}><ChevronLeft size={16} aria-hidden="true" /></button>}
        {s.range === "free" ? (
          <span className="timeline-free">
            <label className="field-inline"><span>{T.range.start}</span><input type="date" aria-label={T.range.start} value={s.rangeStart} max={s.rangeEnd || today} onChange={(e) => set((x) => ({ ...x, rangeStart: e.target.value }))} /></label>
            <label className="field-inline"><span>{T.range.end}</span><input type="date" aria-label={T.range.end} value={s.rangeEnd} min={s.rangeStart || undefined} max={today} onChange={(e) => set((x) => ({ ...x, rangeEnd: e.target.value }))} /></label>
          </span>
        ) : <span className="timeline-text" data-period={dateText(f.start)} aria-live="polite">{periodText(f, s.range)}</span>}
        {cal && <button type="button" className="button button-icon" aria-label={T.range.prev[cal]} title={T.range.prev[cal]} disabled={prev === null} onClick={() => prev !== null && set((x) => ({ ...x, rangeStart: prev }))}><ChevronRight size={16} aria-hidden="true" /></button>}
        {cal && f.running === false && <button type="button" className="button" title={T.range.currentLong} onClick={() => set((x) => ({ ...x, rangeStart: "" }))}>{T.range.current}</button>}
      </div>
      {!freeOk && <p className="error-text" role="alert">{T.range.freeError}</p>}
      <div className="timeline-right">
        <label className="field-inline"><span>{T.comparison.group}</span>
          <select className="selection" aria-label={T.comparison.group} value={s.comparison} onChange={(e) => set((x) => ({ ...x, comparison: e.target.value as Comparison }))}>
            {COMPARISONS.map((v) => <option key={v} value={v}>{T.comparison.names[v]}</option>)}
          </select>
        </label>
      </div>
    </div>
  );
}

export function Dashboard() {
  const { s, now, dashboard, set, report, newDashboard, removeDashboard } = useStore();
  const menu = useMenu();
  const [treeOpen, setTreeOpen] = useState(false);
  const [overview, setOverview] = useState<Overview[]>([]);
  const cadence = Math.floor(now / 10_000);
  useEffect(() => { let gone = false; loadOverview().then((u) => { if (!gone) setOverview(u); }).catch(() => {}); return () => { gone = true; }; }, [cadence, s.seriesList.length]);
  const [dialog, setDialogState] = useState<null | { kind: "newValue" | "name"; id?: string; start: string }>(null);
  const brokerOk = s.brokers.filter((b) => b.status === "connected").length;

  const shift = (start: string, to: string) => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => {
    if (d.id !== z.activeDashboard) return d;
    const a = [...d.tiles], i = a.findIndex((x) => x.id === start), j = a.findIndex((x) => x.id === to);
    if (i < 0 || j < 0) return d;
    const [x] = a.splice(i, 1); a.splice(j, 0, x); return { ...d, tiles: a };
  }) }));
  const newTile = () => set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.activeDashboard ? { ...d, tiles: [...d.tiles, { id: "k" + Date.now(), title: T.dash.newChart, wide: false, comparison: false, seriesList: [] }] } : d)) }));
  const tabMenu = (id: string): MenuEntry[] => {
    const d = s.dashboards.find((x) => x.id === id)!;
    return [
      { label: T.a.rename, onClick: () => setDialogState({ kind: "name", id, start: d.name }) },
      { label: T.dash.duplicate, onClick: () => void newDashboard(T.dash.copy(d.name), d) },
      { kind: "separator" },
      { label: T.a.erase, danger: true, onClick: () => void removeDashboard(id) },
    ];
  };
  const rest = s.seriesList.filter((r) => !r.ended);
  const { style } = useAppearance();
  /** Choose range: calendar ranges start in the current period; "Free" takes the currently visible window as a suggestion. */
  const chooseRange = (id: string) => set((x) => {
    if (id !== "free") return { ...x, range: id, rangeStart: "", rangeEnd: "" };
    if (x.range === "free" && x.rangeStart && x.rangeEnd) return x;
    const f = windowFor({ range: x.range, start: x.rangeStart, end: x.rangeEnd }, now);
    return { ...x, range: "free", rangeStart: dateText(f.start), rangeEnd: dateText(f.end - 1) };
  });
  const row = (r: Series) => overview.find((u) => u.seriesId === r.id);
  // Costs in the chosen range per counter with a price and as a sum (table below)
  const tabChoice: Choice = s.range === "free" ? { range: "free", start: s.rangeStart, end: s.rangeEnd } : CALENDAR[s.range] ? { range: s.range, start: s.rangeStart } : { range: s.range };
  const tabWindow = windowFor(tabChoice, Math.floor(now / 60_000) * 60_000);
  const priceIds = rest.filter(hasPrice).map((r) => r.id).join(",");
  const [cost, setCost] = useState<Record<string, ConsumptionSeries>>({});
  useEffect(() => {
    if (!priceIds) { setCost({}); return; }
    let gone = false;
    loadConsumption(priceIds.split(","), tabWindow.start, Math.max(tabWindow.end, tabWindow.start + 1000), "year").then((d) => { if (!gone) setCost(d); }).catch(() => {});
    return () => { gone = true; };
  }, [priceIds, tabWindow.start, tabWindow.end, s.seriesList]);
  const amount = (id: string) => { const k = cost[id]; if (!k) return null; return k.direction === "generation" ? k.total.earnings ?? null : k.total.cost ?? null; };
  const totalCost = Object.values(cost).reduce((a, k) => a + (k.direction === "consumption" ? k.total.cost ?? 0 : 0), 0);
  const totalEarnings = Object.values(cost).reduce((a, k) => a + (k.direction === "generation" ? k.total.earnings ?? 0 : 0), 0);

  if (!dashboard) return (
    <><div className="page-header"><h1>{T.dash.title}</h1></div>
      {s.loadError ? <Empty title={T.dash.serverGone} text={s.loadError} /> : <p className="small" role="status">{T.dash.loadDashboards}</p>}</>
  );
  return (
    <>
      <div className="page-header">
        <h1>{T.dash.title}</h1>
        <div className="status-row" role="status">
          <Status kind={brokerOk === s.brokers.length && s.brokers.length > 0 ? "ok" : "warn"} text={s.brokers.length ? T.dash.brokerConnected(brokerOk, s.brokers.length) : T.dash.noBroker} />
          {s.loaded && !s.electricity && <Status kind="warn" text={T.dash.liveGone} />}
          {s.loaded && s.electricity && !s.database && <Status kind="warn" text={T.dash.databaseGone} />}
          <span className="small">{T.dash.asOf} <span id="as-of" className="number">{time(now)}</span>{T.a.clock("")}, {timezoneName()}</span>
        </div>
      </div>
      {style !== "glass" && rest.length > 0 && <Metrics dashboard={dashboard} rest={rest} />}
      <CostMetrics />
      <div className="toolbar">
        <div className="tabs" role="tablist" aria-label={T.dash.saved}>
          {s.dashboards.map((d) => (
            <button key={d.id} type="button" role="tab" aria-selected={d.id === dashboard.id} className="tab" data-dashboard={d.id} data-agent={agentName(d.createdBy) ?? undefined}
              title={agentName(d.createdBy) ? T.dash.fromAgentTitle(agentName(d.createdBy)!, d.purpose ?? "") : undefined}
              onClick={() => set((z) => ({ ...z, activeDashboard: d.id }))} onContextMenu={(e) => menu.show(e, `${T.dash.title} ${d.name}`, tabMenu(d.id))}>{d.name}</button>
          ))}
          <button type="button" className="tab tab-newValue" aria-label={T.dash.newDashboard} onClick={() => setDialogState({ kind: "newValue", start: T.dash.newDashboard })}><Plus size={14} aria-hidden="true" /> {T.dash.newValue}</button>
        </div>
        <div className="tools">
          <div className="segment segment-range" role="radiogroup" aria-label={T.range.group}>
            {RANGES.map((z) => (
              <button key={z.id} type="button" role="radio" aria-checked={s.range === z.id} className="segment-button" data-range={z.id} onClick={() => chooseRange(z.id)}>{z.label}</button>
            ))}
          </div>
          <label className="toggle-row"><button type="button" role="switch" aria-checked={s.live} aria-label={T.dash.liveLong} className="toggle" onClick={() => set((z) => ({ ...z, live: !z.live }))}><span className="toggle-button" /></button><span>{T.dash.live}</span></label>
          <button type="button" className="button button-header" aria-pressed={treeOpen} onClick={() => setTreeOpen((o) => !o)}><ListTree size={16} aria-hidden="true" /> {T.dash.topicTree}</button>
          <button type="button" className="button button-primary" onClick={newTile}><Plus size={16} aria-hidden="true" /> {T.dash.addChart}</button>
        </div>
      </div>

      <Timeline now={now} />
      {agentName(dashboard.createdBy) && (
        <p className="small agent-hint" data-agent-dashboard={agentName(dashboard.createdBy)!}>
          <span className="badge badge-info">{T.a.fromAgent}</span> {T.dash.agentHint(agentName(dashboard.createdBy)!, dashboard.purpose ?? "")}
        </p>
      )}
      <div className="dash-interval" data-tree={treeOpen ? "open" : "close"}>
        <section className="tiles" aria-label={T.dash.chartsIn(dashboard.name)}>
          {dashboard.tiles.length === 0
            ? <Empty title={T.dash.empty} text={T.dash.emptyText} />
            : dashboard.tiles.map((k, i) => <TileView key={k.id} k={k} index={i} count={dashboard.tiles.length} shift={shift} />)}
        </section>
        {treeOpen && (
          <aside className="tree-panel panel" aria-label={T.dash.dragTree}>
            <h2>{T.dash.topicTree}</h2>
            <p className="small">{T.dash.treeHint}</p>
            <TopicTree compact />
          </aside>
        )}
      </div>

      <section className="panel values" aria-labelledby="values-title">
        <h2 id="values-title">{T.dash.valuesTitle}</h2>
        {rest.length === 0 ? <Empty title={T.dash.noSeries} text={T.dash.emptySeriesText} action={<button className="button button-primary" onClick={() => walk("topics")}>{T.dash.zuTopics}</button>} /> : (
          <div className="table-frame">
            <table>
              <thead><tr><th scope="col">{T.dash.columns.series}</th><th scope="col" className="number-sp">{T.dash.columns.value}</th><th scope="col" className="number-sp">{T.dash.columns.minimum}</th><th scope="col" className="number-sp">{T.dash.columns.maximum}</th><th scope="col" className="number-sp">{T.dash.columns.mean}</th><th scope="col" className="number-sp">{T.dash.columns.consumption}</th><th scope="col" className="number-sp" title={periodText(tabWindow, s.range)}>{T.cost.column}</th><th scope="col">{T.dash.columns.history}</th></tr></thead>
              <tbody>
                {rest.map((r) => {
                  const u = row(r), e = r.unit ? " " + r.unit : "";
                  const last_value = s.last[r.id]?.value ?? u?.lastValue ?? null;
                  const fmt = (n: number | null | undefined) => (n == null ? "–" : r.type === "state" ? (n >= 0.5 ? T.a.on : T.a.off) : number(n, 1) + e);
                  return (
                    <tr key={r.id} data-series={r.id} onContextMenu={(ev) => menu.show(ev, T.dash.series(r.name), [
                      { label: T.dash.editMetadata, onClick: () => { localStorage.setItem("mqttstat.metaSeries", r.id); walk("settings/metadata"); } },
                      { label: T.dash.toFirst, onClick: () => { const k = dashboard.tiles[0]; if (!k || k.seriesList.some((x) => x.seriesId === r.id)) { report(T.dash.noChartFree); return; } set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === z.activeDashboard ? { ...d, tiles: d.tiles.map((kk, i) => (i === 0 ? { ...kk, seriesList: [...kk.seriesList, { seriesId: r.id, color: PALETTE[kk.seriesList.length % PALETTE.length], axis: "auto" as const, smooth: false }] } : kk)) } : d)) })); } },
                    ])}>
                      <th scope="row"><span className="series-name" title={topicPath(r)}>{displayName(r)}</span></th>
                      <td className="number-sp number">{fmt(last_value)}</td>
                      <td className="number-sp number">{fmt(u?.minimum)}</td><td className="number-sp number">{fmt(u?.maximum)}</td><td className="number-sp number">{r.type === "state" ? "" : fmt(u?.mean)}</td>
                      <td className="number-sp number">{r.kind !== "counter" ? T.a.notApplicable : u?.consumption != null ? number(u.consumption, 2) + e : "–"}</td>
                      <td className="number-sp number" data-cost={amount(r.id) ?? ""}>{r.kind !== "counter" ? T.a.notApplicable : !hasPrice(r) ? T.cost.none : amount(r.id) == null ? "–" : (r.direction === "generation" ? `${T.bar.earnings} ` : "") + euro(amount(r.id))}</td>
                      <td className="spark-cell"><Spark values={u?.history ?? []} /></td>
                    </tr>
                  );
                })}
              </tbody>
              {priceIds && (
                <tfoot>
                  <tr className="total-row" data-total-cost={totalCost} data-total-earnings={totalEarnings}>
                    <th scope="row">{T.cost.total}</th>
                    <td colSpan={5} className="number-sp small">{T.dash.totalCost(euro(totalCost))}{totalEarnings > 0 ? ` · ${T.bar.earnings} ${euro(totalEarnings)} · ${T.cost.net}` : ""}</td>
                    <td className="number-sp number"><strong>{euro(totalCost - totalEarnings)}</strong></td>
                    <td />
                  </tr>
                </tfoot>
              )}
            </table>
          </div>
        )}
        <p className="small">{T.dash.footer(dateTime(now), timezoneName())}{priceIds ? ` ${T.cost.column}: ${periodText(tabWindow, s.range)}. ${T.cost.footnote}` : ""}</p>
      </section>
      {dialog && <NameDialog title={dialog.kind === "newValue" ? T.dash.newDashboard : T.dash.renameDashboard} start={dialog.start} close={() => setDialogState(null)}
        ok={(n) => (dialog.kind === "newValue" ? void newDashboard(n) : set((z) => ({ ...z, dashboards: z.dashboards.map((d) => (d.id === dialog.id ? { ...d, name: n } : d)) })))} />}
    </>
  );
}
