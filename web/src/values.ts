import { useEffect, useMemo, useState } from "react";
import { loadMetricValues, loadConsumption, loadValues, type BarRow, type Band, type Points } from "./api";
import { T } from "./i18n";
import { layerFor, windowFor, comparisonLevel, type Level, type Interval, type Comparison, type Choice } from "./window";

const CADENCE = 10_000;          // charts fetch raw values at most every 10 seconds
const CADENCE_METRIC = 60_000; // hourly and daily metrics change slowly: once per minute

/** Values of the series in the window of the choice; with `comparison` additionally the comparison window (same calendar position one day, one week,
 *  one month or one year earlier). Resolution by the visible span (from the first existing value, so a young series stays fine):
 *  up to 2 days raw values, up to 62 days hourly metrics, above that daily metrics. Metrics also deliver the band minimum to maximum. */
export function useSeriesValues(ids: string[], states: string[], now: number, choice: Choice, comparison: Comparison | null) {
  // forValue: view the values belong to (the "no comparison data" note appears only once the comparison is actually loaded)
  const [snapshot, setSnapshot] = useState<{ data: Record<string, Points>; bands: Record<string, Band>; comparison: Record<string, Points>; level: Level; comparisonLevel: Level | null; forValue: string; error: string }>({ data: {}, bands: {}, comparison: {}, level: "raw", comparisonLevel: null, forValue: "", error: "" });
  const key = ids.join(","), state_series = states.join(",");
  const choiceText = `${choice.range}|${choice.start ?? ""}|${choice.end ?? ""}`;
  // First existing value per view: refines the resolution when the series are younger than the range.
  const [first, setFirst] = useState<{ k: string; t: number }>({ k: "", t: Infinity });
  const view = `${key}|${choiceText}|${comparison ?? ""}`;
  const firstValue = first.k === view ? first.t : Infinity;
  const coarse = windowFor(choice, now, comparison);
  const level = layerFor(coarse.axisEnd - Math.max(coarse.start, Number.isFinite(firstValue) ? firstValue : coarse.start));
  const cadence = coarse.running || coarse.end >= now - 1000 ? Math.floor(now / (level === "raw" ? CADENCE : CADENCE_METRIC)) : 0;   // past periods: no reloading
  const items = useMemo(() => (key ? key.split(",") : []), [key]);
  useEffect(() => {
    let gone = false;
    const f = windowFor(choice, now, comparison);   // now: state at trigger time (tick, choice or series changed)
    const state = new Set(state_series.split(","));
    (async () => {
      let error = "";
      const remember = (e: unknown) => { error ||= e instanceof Error ? e.message : T.a.valuesNotLoadable; };
      // Raw values per series individually (a series that does not load does not take the data from the others); metrics in one query.
      const hole = async (v: number, b: number, level: Level): Promise<{ data: Record<string, Points>; bands: Record<string, Band> }> => {
        if (level === "raw") {
          const pairs = await Promise.all(items.map(async (id) => { try { return [id, await loadValues(id, v, b)] as const; } catch (e) { remember(e); return [id, []] as const; } }));
          return { data: Object.fromEntries(pairs), bands: {} };
        }
        try {
          const k = await loadMetricValues(items, v, b, level);
          return { data: Object.fromEntries(items.map((id) => [id, k[id]?.points ?? []])), bands: Object.fromEntries(items.filter((id) => !state.has(id)).map((id) => [id, k[id]?.band ?? []])) };
        } catch (e) { remember(e); return { data: {}, bands: {} }; }
      };
      // Comparison at the same resolution, only when switched on (otherwise no second query); both queries run at the same time
      const ge = comparison ? comparisonLevel(level, f.gStart, now) : null;
      const [a, g] = await Promise.all([hole(f.start, f.end, level), ge ? hole(f.gStart, f.gEnd, ge) : Promise.resolve({ data: {}, bands: {} })]);
      if (gone) return;
      setSnapshot({ data: a.data, bands: a.bands, comparison: g.data, level, comparisonLevel: ge, forValue: view, error });
      let m = Infinity;
      for (const p of Object.values(a.data)) if (p.length && p[0][0] < m) m = p[0][0];
      if (Number.isFinite(m)) setFirst((x) => (x.k === view && x.t === m ? x : { k: view, t: m }));
    })();
    return () => { gone = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, state_series, cadence, choiceText, comparison, level, view]);
  return { ...snapshot, loaded: snapshot.forValue === view };
}

/** Bars (consumption, cost or mean per grid section) of the series in the window of the choice; with `vergleich` also the comparison window.
 *  Running periods reload once per minute, past ones do not. */
export function useBar(ids: string[], now: number, choice: Choice, comparison: Comparison | null, interval: Interval) {
  const [snapshot, setSnapshot] = useState<{ data: Record<string, BarRow[]>; comparison: Record<string, BarRow[]>; key: string; error: string }>({ data: {}, comparison: {}, key: "", error: "" });
  const key = ids.join(","), choiceText = `${choice.range}|${choice.start ?? ""}|${choice.end ?? ""}`;
  const coarse = windowFor(choice, now, comparison);
  const cadence = coarse.running || coarse.end >= now - 1000 ? Math.floor(now / CADENCE_METRIC) : 0;
  const view = `${key}|${choiceText}|${comparison ?? ""}|${interval}`;
  useEffect(() => {
    if (!key) { setSnapshot({ data: {}, comparison: {}, key: view, error: "" }); return; }
    let gone = false;
    const f = windowFor(choice, now, comparison), items = key.split(",");
    (async () => {
      let error = "";
      const hole = async (v: number, b: number) => {
        try { const d = await loadConsumption(items, v, b, interval); return Object.fromEntries(items.map((id) => [id, d[id]?.table_rows ?? []])); }
        catch (e) { error ||= e instanceof Error ? e.message : T.a.valuesNotLoadable; return {}; }
      };
      // Comparison: the whole comparison period (also beyond today's end), so the bar of the earlier range is complete
      const [a, g] = await Promise.all([hole(f.start, f.end), comparison ? hole(f.gStart, Math.max(f.gEnd, f.gStart + 1000)) : Promise.resolve({})]);
      if (!gone) setSnapshot({ data: a, comparison: g, key: view, error });
    })();
    return () => { gone = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, cadence, choiceText, comparison, interval]);
  return { ...snapshot, loaded: snapshot.key === view };
}
